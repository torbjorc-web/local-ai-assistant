import pytest

from src.job_agent import get_job_profile


def test_build_republication_search_queries_for_withdrawn_usn_job():
    from src.job_agent import build_republication_search_queries

    previous_jobs = [
        {
            "id": 66,
            "title": "Funksjonell rådgiver",
            "employer": "Universitetet i Sørøst-Norge",
            "location": "Vestfold / Drammen",
            "status": "withdrawn",
            "application_status": "applied",
        }
    ]

    queries = build_republication_search_queries(previous_jobs)

    assert len(queries) >= 1
    assert any(
        "Funksjonell rådgiver" in query
        and "Universitetet i Sørøst-Norge" in query
        for query in queries
    )


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param(
            {"status": "active"},
            id="not_withdrawn",
        ),
        pytest.param(
            {"application_status": "not_applied"},
            id="not_applied",
        ),
        pytest.param(
            {"title": ""},
            id="missing_title",
        ),
        pytest.param(
            {"employer": None},
            id="missing_employer",
        ),
    ],
)
def test_republication_search_queries_filter_invalid_jobs(changes):
    from src.job_agent import build_republication_search_queries

    job = {
        "id": 66,
        "title": "Funksjonell rådgiver",
        "employer": "Universitetet i Sørøst-Norge",
        "location": "Vestfold / Drammen",
        "status": "withdrawn",
        "application_status": "applied",
    }

    job.update(changes)

    queries = build_republication_search_queries([job])

    assert queries == []


def test_republication_search_queries_remove_duplicates():
    from src.job_agent import build_republication_search_queries

    job = {
        "id": 66,
        "title": "Funksjonell rådgiver",
        "employer": "Universitetet i Sørøst-Norge",
        "location": "Vestfold / Drammen",
        "status": "withdrawn",
        "application_status": "applied",
    }

    duplicate = {
        **job,
        "id": 99,
    }

    queries = build_republication_search_queries([job, duplicate])

    assert queries == [
        "Funksjonell rådgiver Universitetet i Sørøst-Norge"
    ]


def test_load_withdrawn_applied_jobs_usn_66(tmp_path):
    import sqlite3
    from contextlib import closing

    from src.job_agent import load_withdrawn_applied_jobs

    db_path = tmp_path / "jobs #1.db"

    with closing(sqlite3.connect(db_path)) as con, con:
        con.execute(
            """
            CREATE TABLE Jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT,
                CompanyName TEXT,
                Location TEXT,
                JobURL TEXT,
                Applied INTEGER,
                Status TEXT,
                DateApplied DATE,
                Notes TEXT
            )
            """
        )
        con.execute(
            """
            INSERT INTO Jobs (
                JobID, Position, CompanyName,
                Location, JobURL, Applied,
                Status, DateApplied, Notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                66,
                "Funksjonell rådgiver",
                "Universitetet i Sørøst-Norge",
                "Vestfold",
                "https://example.com/old-usn",
                1,
                "Søkt",
                "2026-12-01",
                "Trukket av arbeidsgiver. Ny utlysning forventes.",
            ),
        )
        con.executemany(
            "INSERT INTO Jobs (JobID, Applied, Notes) VALUES (?, ?, ?)",
            [
                (67, 0, "Trukket av arbeidsgiver"),
                (68, 1, "Stillingen er stengt"),
                (69, 1, None),
            ],
        )

    jobs = load_withdrawn_applied_jobs(db_path)

    assert len(jobs) == 1

    job = jobs[0]
    assert job["id"] == 66
    assert job["title"] == "Funksjonell rådgiver"
    assert job["employer"] == "Universitetet i Sørøst-Norge"
    assert job["location"] == "Vestfold"
    assert job["url"] == "https://example.com/old-usn"
    assert job["status"] == "withdrawn"
    assert job["application_status"] == "applied"

    with closing(sqlite3.connect(db_path)) as con:
        original = con.execute(
            """
            SELECT Applied, Status, DateApplied
            FROM Jobs
            WHERE JobID = 66
            """
        ).fetchone()

    assert original == (1, "Søkt", "2026-12-01")


def test_load_withdrawn_applied_jobs_does_not_create_database(tmp_path):
    import sqlite3

    from src.job_agent import load_withdrawn_applied_jobs

    db_path = tmp_path / "missing.db"

    with pytest.raises(sqlite3.OperationalError):
        load_withdrawn_applied_jobs(db_path)

    assert not db_path.exists()


def test_detects_republished_usn_job():
    from src.job_agent import match_republished_job

    previous = {
        "id": 42,
        "employer": "Universitetet i Sørøst-Norge",
        "title": "Funksjonell rådgiver",
        "location": "Drammen",
        "status": "withdrawn",
        "application_status": "applied",
        "url": "https://example.com/old-usn",
    }

    new = {
        "employer": "Universitetet i Sørøst-Norge (USN)",
        "title": "Funksjonell rådgiver",
        "location": "Drammen",
        "url": "https://example.com/new-usn",
    }

    result = match_republished_job(previous, new)

    assert result["is_republication"] is True
    assert result["previous_job_id"] == 42
    assert result["requires_confirmation"] is True
    assert result["score"] >= 85


@pytest.mark.parametrize(
    "previous_changes,new_changes",
    [
        pytest.param(
            {},
            {"employer": "Universitetet i Oslo"},
            id="different_employer",
        ),
        pytest.param(
            {},
            {"title": "Systemutvikler"},
            id="different_title",
        ),
        pytest.param(
            {},
            {"url": "https://example.com/old-usn"},
            id="same_url",
        ),
        pytest.param(
            {"status": "active"},
            {},
            id="not_withdrawn",
        ),
        pytest.param(
            {"application_status": "not_applied"},
            {},
            id="not_applied",
        ),
    ],
)
def test_republished_job_rejects_false_matches(
    previous_changes, new_changes
):
    from src.job_agent import match_republished_job

    previous = {
        "id": 42,
        "employer": "Universitetet i Sørøst-Norge",
        "title": "Funksjonell rådgiver",
        "location": "Drammen",
        "status": "withdrawn",
        "application_status": "applied",
        "url": "https://example.com/old-usn",
    }

    new = {
        "employer": "Universitetet i Sørøst-Norge (USN)",
        "title": "Funksjonell rådgiver",
        "location": "Drammen",
        "url": "https://example.com/new-usn",
    }

    previous.update(previous_changes)
    new.update(new_changes)

    result = match_republished_job(previous, new)

    assert result["is_republication"] is False
    assert result["requires_confirmation"] is False


def test_job_profile_contains_preferred_roles():
    profile = get_job_profile()

    assert "systemforvalter" in profile["preferred_roles"]
    assert "applikasjonsforvalter" in profile["preferred_roles"]
    assert "power_bi" in profile["preferred_roles"]
    assert "microsoft_365" in profile["preferred_roles"]
    assert "azure" in profile["preferred_roles"]


def test_job_profile_contains_location_preferences():
    profile = get_job_profile()

    assert profile["preferred_locations"] == [
        "Drammen",
        "Asker",
        "Oslo",
    ]
    assert profile["excluded_locations"] == [
        "Østfold",
    ]
    assert profile["max_commute_minutes"] == 65


def test_job_profile_allows_65_minute_commute():
    from src.job_agent import get_job_profile

    profile = get_job_profile()

    assert profile["max_commute_minutes"] == 65


def test_load_job_search_profile_reads_toml(tmp_path):
    from src.job_agent import load_job_search_profile

    config_path = tmp_path / "job_search.toml"

    config_path.write_text(
        """
preferred_roles = [
    "applikasjonsforvalter",
    "systemforvalter",
    "Power BI",
]
preferred_locations = [
    "Drammen",
    "Asker",
    "Oslo",
]
excluded_locations = [
    "Østfold",
]
max_commute_minutes = 65
""".strip(),
        encoding="utf-8",
    )

    profile = load_job_search_profile(config_path)

    assert profile == {
        "preferred_roles": [
            "applikasjonsforvalter",
            "systemforvalter",
            "Power BI",
        ],
        "preferred_locations": [
            "Drammen",
            "Asker",
            "Oslo",
        ],
        "excluded_locations": [
            "Østfold",
        ],
        "max_commute_minutes": 65,
    }


def test_load_job_search_profile_rejects_negative_max_commute(
    tmp_path,
):
    import pytest

    from src.job_agent import load_job_search_profile

    config_path = tmp_path / "job_search.toml"

    config_path.write_text(
        """
preferred_roles = [
    "systemforvalter",
]
preferred_locations = [
    "Drammen",
]
excluded_locations = [
    "Østfold",
]
max_commute_minutes = -1
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="max_commute_minutes",
    ):
        load_job_search_profile(config_path)


def test_load_job_search_profile_rejects_non_integer_max_commute(
    tmp_path,
):
    import pytest

    from src.job_agent import load_job_search_profile

    config_path = tmp_path / "job_search.toml"

    config_path.write_text(
        """
preferred_roles = [
    "systemforvalter",
]
preferred_locations = [
    "Drammen",
]
excluded_locations = [
    "Østfold",
]
max_commute_minutes = "65"
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="max_commute_minutes",
    ):
        load_job_search_profile(config_path)


def test_load_job_search_profile_rejects_missing_max_commute(
    tmp_path,
):
    import pytest

    from src.job_agent import load_job_search_profile

    config_path = tmp_path / "job_search.toml"

    config_path.write_text(
        """
preferred_roles = [
    "systemforvalter",
]
preferred_locations = [
    "Drammen",
]
excluded_locations = [
    "Østfold",
]
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="max_commute_minutes",
    ):
        load_job_search_profile(config_path)


def test_load_job_search_profile_rejects_non_list_preferred_roles(
    tmp_path,
):
    import pytest

    from src.job_agent import load_job_search_profile

    config_path = tmp_path / "job_search.toml"

    config_path.write_text(
        """
preferred_roles = "systemforvalter"

preferred_locations = [
    "Drammen",
]

excluded_locations = [
    "Østfold",
]

max_commute_minutes = 65
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="preferred_roles",
    ):
        load_job_search_profile(config_path)


def test_load_job_search_profile_rejects_non_list_preferred_locations(
    tmp_path,
):
    import pytest

    from src.job_agent import load_job_search_profile

    config_path = tmp_path / "job_search.toml"

    config_path.write_text(
        """
preferred_roles = [
    "systemforvalter",
]

preferred_locations = "Drammen"

excluded_locations = [
    "Østfold",
]

max_commute_minutes = 65
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="preferred_locations",
    ):
        load_job_search_profile(config_path)


def test_load_job_search_profile_rejects_non_list_excluded_locations(
    tmp_path,
):
    import pytest

    from src.job_agent import load_job_search_profile

    config_path = tmp_path / "job_search.toml"

    config_path.write_text(
        """
preferred_roles = [
    "systemforvalter",
]

preferred_locations = [
    "Drammen",
]

excluded_locations = "Østfold"

max_commute_minutes = 65
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="excluded_locations",
    ):
        load_job_search_profile(config_path)


def test_default_job_search_profile_reads_configured_toml(tmp_path):
    from src.job_agent import default_job_search_profile

    config_path = tmp_path / "job_search.toml"

    config_path.write_text(
        """
preferred_roles = [
    "systemforvalter",
    "Power BI",
]
preferred_locations = [
    "Drammen",
    "Asker",
]
excluded_locations = [
    "Østfold",
]
max_commute_minutes = 60
""".strip(),
        encoding="utf-8",
    )

    profile = default_job_search_profile(
        config_path=config_path,
    )

    assert profile == {
        "preferred_roles": [
            "systemforvalter",
            "Power BI",
        ],
        "preferred_locations": [
            "Drammen",
            "Asker",
        ],
        "excluded_locations": [
            "Østfold",
        ],
        "max_commute_minutes": 60,
    }


def test_default_job_search_profile_loads_repository_config(
    monkeypatch,
    tmp_path,
):
    import src.job_agent as module

    config_path = tmp_path / "job_search.toml"

    config_path.write_text(
        """
preferred_roles = [
    "applikasjonsforvalter",
    "systemforvalter",
    "Power BI",
]
preferred_locations = [
    "Drammen",
    "Asker",
    "Oslo",
]
excluded_locations = [
    "Østfold",
]
max_commute_minutes = 65
""".strip(),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        module,
        "DEFAULT_JOB_SEARCH_CONFIG_PATH",
        config_path,
    )

    profile = module.default_job_search_profile()

    assert profile == module.load_job_search_profile(
        config_path,
    )


def test_repository_job_search_config_exists_and_is_default():
    import src.job_agent as module

    assert module.DEFAULT_JOB_SEARCH_CONFIG_PATH.is_file()

    profile = module.default_job_search_profile()

    assert profile == module.load_job_search_profile(
        module.DEFAULT_JOB_SEARCH_CONFIG_PATH,
    )


def test_verified_discovery_domains_are_loaded_from_config():
    from src.job_agent import get_verified_discovery_domains

    config = {
        "verified_discovery_domains": [
            "example-employer.no",
            "example.webcruiter.com",
        ]
    }

    domains = get_verified_discovery_domains(config)

    assert domains == {
        "example-employer.no",
        "example.webcruiter.com",
    }


def test_verified_discovery_domains_default_to_empty_set():
    from src.job_agent import get_verified_discovery_domains

    domains = get_verified_discovery_domains({})

    assert domains == set()


def test_default_job_search_profile_is_broad():
    from src.job_agent import (
        build_job_search_queries,
        default_job_search_profile,
    )

    profile = default_job_search_profile()

    assert "systemforvalter" in profile["preferred_roles"]
    assert "applikasjonsforvalter" in profile["preferred_roles"]
    assert "Power BI" in profile["preferred_roles"]
    assert "Microsoft 365" in profile["preferred_roles"]
    assert "Azure" in profile["preferred_roles"]

    assert profile["preferred_locations"][:3] == [
        "Drammen",
        "Asker",
        "Oslo",
    ]

    queries = build_job_search_queries(profile)

    assert "systemforvalter Drammen" in queries
    assert "applikasjonsforvalter Drammen" in queries
    assert "Power BI Oslo" in queries

    assert len(queries) > 10


def test_default_job_search_profile_includes_data_engineer():
    from src.job_agent import default_job_search_profile

    profile = default_job_search_profile()

    assert "data engineer" in [
        role.lower()
        for role in profile["preferred_roles"]
    ]


def test_arbeidsplassen_normalize_feed_rejects_unmatched_developer_title_with_default_profile():
    from src.arbeidsplassen_feed import ArbeidsplassenJobProvider
    from src.job_agent import default_job_search_profile

    title = "Software Developer"
    feed_payload = {
        "items": [
            {
                "_feed_entry": {
                    "status": "ACTIVE",
                    "title": title,
                    "municipal": "Drammen",
                    "uuid": "unmatched-developer",
                },
                "title": title,
                "url": "https://example.test/jobs/unmatched-developer",
                "content_text": "Synthetic diagnostic listing",
            }
        ]
    }
    diagnostics = {}

    candidates = ArbeidsplassenJobProvider().normalize_feed(
        feed_payload,
        profile=default_job_search_profile(),
        diagnostics=diagnostics,
    )

    assert candidates == []
    assert diagnostics["role_rejected_titles"] == [title]
    assert diagnostics["role_rejected"] == 1
    assert diagnostics["location_rejected"] == 0


def test_arbeidsplassen_normalize_feed_accepts_english_role_with_default_profile():
    from src.arbeidsplassen_feed import ArbeidsplassenJobProvider
    from src.job_agent import (
        default_job_search_profile,
        should_reject_job,
    )

    title = "Full Stack Developer & Data Analyst (.NET)"
    feed_payload = {
        "items": [
            {
                "_feed_entry": {
                    "status": "ACTIVE",
                    "title": title,
                    "municipal": "Drammen",
                    "uuid": "english-role-drammen",
                },
                "title": title,
                "url": "https://example.test/jobs/english-role-drammen",
                "content_text": "Synthetic diagnostic listing",
            },
            {
                "_feed_entry": {
                    "status": "ACTIVE",
                    "title": "Data Engineer",
                    "municipal": "Fredrikstad, Østfold",
                    "uuid": "data-engineer-ostfold",
                },
                "title": "Data Engineer",
                "url": "https://example.test/jobs/data-engineer-ostfold",
                "content_text": "Synthetic location-filter listing",
            },
        ]
    }
    diagnostics = {}

    candidates = ArbeidsplassenJobProvider().normalize_feed(
        feed_payload,
        profile=default_job_search_profile(),
        diagnostics=diagnostics,
    )

    assert diagnostics["location_rejected"] == 1
    assert should_reject_job(
        {
            "position": "Senior Data Engineer",
            "location": "Drammen",
            "required": ["Minimum 8 års erfaring med SQL"],
        }
    ) is True
    assert candidates == [
        {
            "source": "arbeidsplassen",
            "title": title,
            "url": "https://example.test/jobs/english-role-drammen",
            "content": "Synthetic diagnostic listing",
            "source_id": "english-role-drammen",
        }
    ]
    assert diagnostics["role_rejected_titles"] == []


def test_job_agent_rejects_clearly_senior_role():
    from src.job_agent import should_reject_job

    job = {
        "position": "Senior Systemforvalter",
        "location": "Drammen",
        "required": ["Minimum 8 års erfaring med SQL"],
    }

    assert should_reject_job(job) is True


def test_job_agent_does_not_reject_non_senior_role():
    from src.job_agent import should_reject_job

    job = {
        "position": "Systemforvalter",
        "location": "Drammen",
    }

    assert should_reject_job(job) is False


def test_job_agent_rejects_excluded_location():
    from src.job_agent import should_reject_job

    job = {
        "position": "Systemforvalter",
        "location": "Østfold",
    }

    assert should_reject_job(job) is True


def test_job_agent_rejects_expired_deadline():
    from datetime import date

    from src.job_agent import should_reject_job

    job = {
        "position": "Systemforvalter",
        "location": "Drammen",
        "deadline": date(2026, 12, 1),
    }

    assert should_reject_job(
        job,
        today=date(2026, 12, 3),
    ) is True


def test_job_agent_does_not_reject_missing_deadline():
    from datetime import date

    from src.job_agent import should_reject_job

    job = {
        "position": "Systemforvalter",
        "location": "Drammen",
    }

    assert should_reject_job(
        job,
        today=date(2026, 12, 3),
    ) is False


def test_job_agent_does_not_reject_deadline_today():
    from datetime import date

    from src.job_agent import should_reject_job

    job = {
        "position": "Systemforvalter",
        "location": "Drammen",
        "deadline": date(2026, 12, 3),
    }

    assert should_reject_job(
        job,
        today=date(2026, 12, 3),
    ) is False


def test_job_score_weights_total_100():
    from src.job_agent import get_job_score_weights

    weights = get_job_score_weights()

    assert weights == {
        "professional_match": 30,
        "requirements_match": 15,
        "energy_match": 15,
        "accommodation_potential": 10,
        "commute": 10,
        "career_value": 10,
        "technology_communication": 5,
        "deadline_priority": 5,
    }

    assert sum(weights.values()) == 100


def test_calculate_known_job_score_normalizes_only_known_scores():
    from src.job_agent import calculate_known_job_score

    scores = {
        "professional_match": 30,
        "requirements_match": 15,
        "technology_communication": 5,
        "deadline_priority": 5,
    }

    result = calculate_known_job_score(scores)

    assert result["raw_score"] == 55
    assert result["known_weight"] == 55
    assert result["job_score"] == 100


def test_calculate_known_job_score_normalizes_partial_known_scores():
    from src.job_agent import calculate_known_job_score

    scores = {
        "professional_match": 15,
        "requirements_match": 15,
        "technology_communication": 5,
        "deadline_priority": 0,
    }

    result = calculate_known_job_score(scores)

    assert result["raw_score"] == 35
    assert result["known_weight"] == 55
    assert result["job_score"] == 64


def test_calculate_job_score_returns_100_for_full_scores():
    from src.job_agent import calculate_job_score

    scores = {
        "professional_match": 30,
        "requirements_match": 15,
        "energy_match": 15,
        "accommodation_potential": 10,
        "commute": 10,
        "career_value": 10,
        "technology_communication": 5,
        "deadline_priority": 5,
    }

    assert calculate_job_score(scores) == 100


def test_calculate_job_score_rejects_score_above_weight():
    from src.job_agent import calculate_job_score

    scores = {
        "professional_match": 31,
    }

    with pytest.raises(
        ValueError,
        match="professional_match",
    ):
        calculate_job_score(scores)


def test_calculate_job_score_rejects_negative_score():
    from src.job_agent import calculate_job_score

    scores = {
        "professional_match": -1,
    }

    with pytest.raises(
        ValueError,
        match="professional_match",
    ):
        calculate_job_score(scores)


def test_calculate_confidence_score_returns_100_when_all_known():
    from src.job_agent import calculate_confidence_score

    known_fields = {
        "professional_match": True,
        "requirements_match": True,
        "energy_match": True,
        "accommodation_potential": True,
        "commute": True,
        "career_value": True,
        "technology_communication": True,
        "deadline_priority": True,
    }

    assert calculate_confidence_score(known_fields) == 100


def test_calculate_confidence_score_uses_weights():
    from src.job_agent import calculate_confidence_score

    known_fields = {
        "professional_match": False,
        "requirements_match": True,
        "energy_match": True,
        "accommodation_potential": True,
        "commute": True,
        "career_value": True,
        "technology_communication": True,
        "deadline_priority": True,
    }

    assert calculate_confidence_score(known_fields) == 70


def test_calculate_confidence_score_returns_zero_when_none_known():
    from src.job_agent import calculate_confidence_score

    known_fields = {
        "professional_match": False,
        "requirements_match": False,
        "energy_match": False,
        "accommodation_potential": False,
        "commute": False,
        "career_value": False,
        "technology_communication": False,
        "deadline_priority": False,
    }

    assert calculate_confidence_score(known_fields) == 0


def test_find_job_by_url_returns_existing_job(tmp_path):
    import sqlite3

    from src.services.job_database import find_job_by_url

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT,
            Applied INTEGER DEFAULT 0,
            Status TEXT DEFAULT 'Vurderes'
        )
        """
    )
    db.execute(
        """
        INSERT INTO Jobs (
            Position,
            CompanyName,
            JobURL
        )
        VALUES (?, ?, ?)
        """,
        (
            "Systemforvalter IT",
            "Lindum AS",
            "job-105",
        ),
    )
    db.commit()
    db.close()

    job = find_job_by_url(
        db_path,
        "job-105",
    )

    assert job is not None
    assert job["Position"] == "Systemforvalter IT"
    assert job["CompanyName"] == "Lindum AS"


def test_find_job_by_url_matches_html_wrapped_stored_url(tmp_path):
    import sqlite3

    from src.services.job_database import find_job_by_url

    db_path = tmp_path / "jobs.db"

    scheme = "https" + "://"
    clean_url = scheme + "example.test/jobs/dataanalytiker"
    stored_url = (
        '<a href="' + clean_url + '" target="_blank">'
        + clean_url
        + "</a>"
    )

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT,
            Applied INTEGER DEFAULT 0,
            Status TEXT DEFAULT 'Vurderes'
        )
        """
    )
    db.execute(
        """
        INSERT INTO Jobs (
            Position,
            CompanyName,
            JobURL,
            Applied,
            Status
        )
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            "Dataanalytiker i Osloskolen",
            "Oslo kommune, Utdanningsetaten",
            stored_url,
            1,
            "Søkt",
        ),
    )
    db.commit()
    db.close()

    job = find_job_by_url(
        db_path,
        clean_url,
    )

    assert job is not None
    assert job["Position"] == "Dataanalytiker i Osloskolen"
    assert job["Applied"] == 1
    assert job["Status"] == "Søkt"


def test_find_job_by_url_returns_none_when_missing(tmp_path):
    import sqlite3

    from src.services.job_database import find_job_by_url

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    job = find_job_by_url(
        db_path,
        "missing-job",
    )

    assert job is None


def test_find_job_by_company_and_position_returns_existing_job(
    tmp_path,
):
    import sqlite3

    from src.services.job_database import find_job_by_company_and_position

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.execute(
        """
        INSERT INTO Jobs (
            Position,
            CompanyName,
            JobURL
        )
        VALUES (?, ?, ?)
        """,
        (
            "Systemforvalter IT",
            "Lindum AS",
            "job-105",
        ),
    )
    db.commit()
    db.close()

    job = find_job_by_company_and_position(
        db_path,
        company_name="Lindum AS",
        position="Systemforvalter IT",
    )

    assert job is not None
    assert job["Position"] == "Systemforvalter IT"
    assert job["CompanyName"] == "Lindum AS"


def test_find_existing_job_matches_by_url_first(tmp_path):
    import sqlite3

    from src.services.job_database import find_existing_job

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.execute(
        """
        INSERT INTO Jobs (
            Position,
            CompanyName,
            JobURL
        )
        VALUES (?, ?, ?)
        """,
        (
            "Systemforvalter IT",
            "Lindum AS",
            "job-105",
        ),
    )
    db.commit()
    db.close()

    result = find_existing_job(
        db_path,
        job_url="job-105",
        company_name="Annet selskap",
        position="Annen stilling",
    )

    assert result is not None
    assert result["match_type"] == "url"
    assert result["job"]["JobID"] == 1


def test_find_existing_job_falls_back_to_company_and_position(
    tmp_path,
):
    import sqlite3

    from src.services.job_database import find_existing_job

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.execute(
        """
        INSERT INTO Jobs (
            Position,
            CompanyName,
            JobURL
        )
        VALUES (?, ?, ?)
        """,
        (
            "Systemforvalter IT",
            "Lindum AS",
            "old-url",
        ),
    )
    db.commit()
    db.close()

    result = find_existing_job(
        db_path,
        job_url="new-url",
        company_name="Lindum AS",
        position="Systemforvalter IT",
    )

    assert result is not None
    assert result["match_type"] == "company_position"
    assert result["job"]["JobID"] == 1


def test_find_existing_job_returns_none_when_no_match(tmp_path):
    import sqlite3

    from src.services.job_database import find_existing_job

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    result = find_existing_job(
        db_path,
        job_url="new-job",
        company_name="Nytt selskap",
        position="Systemforvalter",
    )

    assert result is None


def test_candidate_cv_path_uses_configured_path(
    monkeypatch,
):
    from pathlib import Path

    from src.job_agent import get_candidate_cv_path

    monkeypatch.setenv(
        "JOB_AGENT_CV_PATH",
        r"C:\test\candidate_cv.docx",
    )

    cv_path = get_candidate_cv_path()

    assert cv_path == Path(
        r"C:\test\candidate_cv.docx"
    )


def test_candidate_cv_path_rejects_missing_configuration(
    monkeypatch,
):
    import pytest

    from src.job_agent import get_candidate_cv_path

    monkeypatch.delenv(
        "JOB_AGENT_CV_PATH",
        raising=False,
    )

    with pytest.raises(
        ValueError,
        match="Candidate CV path is not configured",
    ):
        get_candidate_cv_path()


def test_job_database_path_uses_configured_path(
    monkeypatch,
    tmp_path,
):
    from src.job_agent import get_job_database_path

    db_path = tmp_path / "jobs.db"

    monkeypatch.setenv(
        "JOB_AGENT_DB_PATH",
        str(db_path),
    )

    result = get_job_database_path()

    assert result == db_path


def test_job_database_path_rejects_missing_configuration(
    monkeypatch,
):
    import pytest

    from src.job_agent import get_job_database_path

    monkeypatch.delenv(
        "JOB_AGENT_DB_PATH",
        raising=False,
    )

    with pytest.raises(
        ValueError,
        match="Job database path is not configured",
    ):
        get_job_database_path()


def test_read_cv_text_reads_docx_content(tmp_path):
    import zipfile

    from src.services.candidate_profile import read_cv_text

    cv_path = tmp_path / "candidate.docx"

    document_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <w:document
        xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
        <w:body>
            <w:p>
                <w:r>
                    <w:t>Python og Power BI</w:t>
                </w:r>
            </w:p>
            <w:p>
                <w:r>
                    <w:t>Erfaring med systemforvaltning</w:t>
                </w:r>
            </w:p>
        </w:body>
    </w:document>
    """

    with zipfile.ZipFile(cv_path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            document_xml,
        )

    text = read_cv_text(cv_path)

    assert "Python og Power BI" in text
    assert "Erfaring med systemforvaltning" in text


def test_find_skill_evidence_returns_documented_skill():
    from src.services.candidate_profile import (
        find_skill_evidence,
    )

    cv_text = (
        "Data og BI: Power BI, DAX, Power Query, datamodellering og SQL.\n"
        "Rapportering i Power BI for ledergruppen."
    )

    evidence = find_skill_evidence(
        cv_text,
        "Power BI",
    )

    assert evidence is not None
    assert evidence["skill"] == "Power BI"
    assert evidence["status"] == "documented"
    assert evidence["evidence"] == [
        "Data og BI: Power BI, DAX, Power Query, datamodellering og SQL.",
        "Rapportering i Power BI for ledergruppen.",
    ]


def test_find_skill_evidence_returns_none_for_unknown_skill():
    from src.services.candidate_profile import (
        find_skill_evidence,
    )

    cv_text = (
        "Data og BI: Power BI, DAX, Power Query, "
        "datamodellering og SQL."
    )

    evidence = find_skill_evidence(
        cv_text,
        "Kubernetes",
    )

    assert evidence is None


def test_build_candidate_profile_classifies_skills():
    from src.services.candidate_profile import (
        build_candidate_profile,
    )

    cv_text = (
        "Kjernekompetanse\n"
        "Data og BI: Power BI, DAX og SQL.\n"
        "Utvikling: Python og Django.\n"
    )

    profile = build_candidate_profile(
        cv_text,
        skills=[
            "Power BI",
            "Python",
            "Kubernetes",
        ],
    )

    assert profile["skills"]["Power BI"]["status"] == "documented"
    assert "Data og BI: Power BI, DAX og SQL." in (
        profile["skills"]["Power BI"]["evidence"]
    )

    assert profile["skills"]["Python"]["status"] == "documented"
    assert "Utvikling: Python og Django." in (
        profile["skills"]["Python"]["evidence"]
    )

    assert profile["skills"]["Kubernetes"]["status"] == "unknown"
    assert profile["skills"]["Kubernetes"]["evidence"] is None


def test_find_skill_evidence_does_not_match_git_inside_github():
    from src.services.candidate_profile import (
        find_skill_evidence,
    )

    cv_text = (
        "github.com/example\n"
        "Databaser og verktoy: SQLite, Git, GitHub og testing."
    )

    evidence = find_skill_evidence(
        cv_text,
        "Git",
    )

    assert evidence is not None
    assert evidence["status"] == "documented"
    assert evidence["evidence"] == [
        "Databaser og verktoy: SQLite, Git, GitHub og testing."
    ]




def test_find_skill_evidence_returns_multiple_matches():
    from src.services.candidate_profile import (
        find_skill_evidence,
    )

    cv_text = (
        "Profil: Erfaring med Power BI og dataanalyse.\n"
        "Data og BI: Power BI, DAX og Power Query.\n"
        "Utvikling: Python og Django.\n"
        "Prosjekt: Dashboard utviklet i Power BI."
    )

    evidence = find_skill_evidence(
        cv_text,
        "Power BI",
    )

    assert evidence is not None
    assert evidence["status"] == "documented"
    assert evidence["evidence"] == [
        "Profil: Erfaring med Power BI og dataanalyse.",
        "Data og BI: Power BI, DAX og Power Query.",
        "Prosjekt: Dashboard utviklet i Power BI.",
    ]


def test_classify_skill_evidence_detects_project_evidence():
    from src.services.candidate_profile import (
        classify_skill_evidence,
    )

    evidence = (
        "Prosjekt: Dashboard utviklet i Power BI."
    )

    evidence_type = classify_skill_evidence(
        evidence,
    )

    assert evidence_type == "project"


def test_classify_skill_evidence_detects_training_evidence():
    from src.services.candidate_profile import (
        classify_skill_evidence,
    )

    evidence = (
        "Microsoft Learn-opplæring innen Azure, "
        "Microsoft Entra ID og Microsoft 365."
    )

    evidence_type = classify_skill_evidence(
        evidence,
    )

    assert evidence_type == "training"


def test_classify_skill_evidence_detects_competence_evidence():
    from src.services.candidate_profile import (
        classify_skill_evidence,
    )

    evidence = (
        "Data og BI: Power BI, DAX, "
        "Power Query og SQL."
    )

    evidence_type = classify_skill_evidence(
        evidence,
    )

    assert evidence_type == "competence"


def test_build_candidate_profile_classifies_evidence_types():
    from src.services.candidate_profile import (
        build_candidate_profile,
    )

    cv_text = (
        "Data og BI: Power BI, DAX og Power Query.\n"
        "Prosjekt: Dashboard utviklet i Power BI."
    )

    profile = build_candidate_profile(
        cv_text,
        skills=[
            "Power BI",
        ],
    )

    power_bi = profile["skills"]["Power BI"]

    assert power_bi["status"] == "documented"
    assert power_bi["evidence_types"] == [
        "competence",
        "project",
    ]


def test_match_job_requirements_uses_candidate_profile():
    from src.services.candidate_profile import (
        match_job_requirements,
    )

    candidate_profile = {
        "skills": {
            "Power BI": {
                "status": "documented",
                "evidence": ["Data og BI: Power BI."],
                "evidence_types": ["competence"],
            },
            "Python": {
                "status": "documented",
                "evidence": ["Utvikling: Python og Django."],
                "evidence_types": ["mention"],
            },
            "Kubernetes": {
                "status": "unknown",
                "evidence": None,
                "evidence_types": [],
            },
        },
    }

    requirements = [
        "Power BI",
        "Python",
        "Kubernetes",
    ]

    result = match_job_requirements(
        candidate_profile,
        requirements,
    )

    assert result == {
        "matched": [
            "Power BI",
            "Python",
        ],
        "unknown": [
            "Kubernetes",
        ],
    }


def test_calculate_professional_match_returns_full_score_when_all_matched():
    from src.job_agent import calculate_professional_match

    requirement_match = {
        "matched": [
            "Power BI",
            "Python",
            "SQL",
        ],
        "unknown": [],
    }

    score = calculate_professional_match(
        requirement_match,
    )

    assert score == 30


def test_professional_match_returns_none_when_any_requirement_is_unknown():
    from src.job_agent import calculate_professional_match

    requirement_match = {
        "matched": [
            "Power BI",
            "Python",
        ],
        "unknown": [
            "Kubernetes",
        ],
    }

    score = calculate_professional_match(
        requirement_match,
    )

    assert score is None


def test_professional_match_returns_none_when_all_unknown():
    from src.job_agent import calculate_professional_match

    requirement_match = {
        "matched": [],
        "unknown": [
            "Kubernetes",
            "Terraform",
            "Ansible",
        ],
    }

    score = calculate_professional_match(
        requirement_match,
    )

    assert score is None


def test_partial_unknown_requirements_do_not_receive_full_match_scores():
    from src.job_agent import (
        calculate_professional_match,
        calculate_requirements_match,
    )

    requirement_match = {
        "matched": [
            "SQL",
        ],
        "unknown": [
            "ERP-løsninger",
            "integrasjoner mellom virksomhetssystemer",
            "database og dataforvaltning",
            "IKT-teknisk drift av virksomhetsapplikasjoner",
        ],
    }

    professional_match = calculate_professional_match(
        requirement_match
    )
    requirements_match = calculate_requirements_match(
        requirement_match
    )

    assert professional_match is None
    assert requirements_match is None


def test_partial_requirements_do_not_receive_full_match_scores():
    from src.job_agent import (
        calculate_professional_match,
        calculate_requirements_match,
        is_professional_match_known,
        is_requirements_match_known,
    )

    requirement_match = {
        "matched": [
            "SQL",
        ],
        "partial": [
            "database og dataforvaltning",
        ],
        "unknown": [],
    }

    assert calculate_professional_match(
        requirement_match
    ) is None

    assert calculate_requirements_match(
        requirement_match
    ) is None

    assert is_professional_match_known(
        requirement_match
    ) is False

    assert is_requirements_match_known(
        requirement_match
    ) is False


def test_professional_match_is_not_fully_known_with_unknown_requirements():
    from src.job_agent import (
        is_professional_match_known,
    )

    requirement_match = {
        "matched": [
            "Power BI",
            "Python",
        ],
        "unknown": [
            "Kubernetes",
        ],
    }

    is_known = is_professional_match_known(
        requirement_match,
    )

    assert is_known is False


def test_professional_match_is_known_when_no_unknown_requirements():
    from src.job_agent import (
        is_professional_match_known,
    )

    requirement_match = {
        "matched": [
            "Power BI",
            "Python",
        ],
        "unknown": [],
    }

    is_known = is_professional_match_known(
        requirement_match,
    )

    assert is_known is True


def test_confidence_excludes_unknown_professional_match_weight():
    from src.job_agent import calculate_confidence_score

    known_fields = {
        "professional_match": False,
        "requirements_match": True,
        "energy_match": True,
        "accommodation_potential": True,
        "commute": True,
        "career_value": True,
        "technology_communication": True,
        "deadline_priority": True,
    }

    confidence = calculate_confidence_score(
        known_fields,
    )

    assert confidence == 70


def test_structure_job_ad_extracts_basic_requirements():
    from src.services.job_advertisement import structure_job_advertisement

    advertisement = """
    Stilling: Systemforvalter IT
    Arbeidsgiver: Eksempel AS
    Sted: Drammen
    Søknadsfrist: 2026-12-10

    Kvalifikasjoner:
    - Minimum 3 års erfaring med Microsoft Azure
    - Erfaring med Microsoft 365
    - God muntlig og skriftlig norsk

    Det er ønskelig med erfaring innen automatisering.
    """

    result = structure_job_advertisement(advertisement)

    assert result["position"] == "Systemforvalter IT"
    assert result["company"] == "Eksempel AS"
    assert result["location"] == "Drammen"
    assert result["deadline"] == "2026-12-10"

    assert result["required"] == [
        "Minimum 3 års erfaring med Microsoft Azure",
        "Erfaring med Microsoft 365",
        "God muntlig og skriftlig norsk",
    ]

    assert result["preferred"] == [
        "erfaring innen automatisering",
    ]


def test_structure_job_ad_extracts_required_years_of_experience():
    from src.services.job_advertisement import structure_job_advertisement

    advertisement = """
    Stilling: Systemforvalter IT
    Arbeidsgiver: Eksempel AS

    Kvalifikasjoner:
    - Minimum 3 års erfaring med Microsoft Azure
    """

    result = structure_job_advertisement(advertisement)

    assert result["requirements"] == [
        {
            "skill": "Microsoft Azure",
            "minimum_years": 3,
            "required": True,
        }
    ]


def test_structure_job_ad_extracts_required_experience_range():
    from src.services.job_advertisement import structure_job_advertisement

    advertisement = """
    Stilling: Systemforvalter IT
    Arbeidsgiver: Eksempel AS

    Kvalifikasjoner:
    - Minimum 3-5 års erfaring med Microsoft Azure
    """

    result = structure_job_advertisement(advertisement)

    assert result["requirements"] == [
        {
            "skill": "Microsoft Azure",
            "minimum_years": 3,
            "maximum_years": 5,
            "required": True,
        }
    ]


def test_match_requirement_does_not_treat_documented_skill_as_years_experience():
    from src.services.candidate_profile import build_candidate_profile
    from src.services.job_matching import match_requirement

    cv_text = """
    Microsoft og sky:
    Microsoft Learn-opplæring innen Azure, Microsoft Entra ID
    og Microsoft 365.
    """

    candidate_profile = build_candidate_profile(
        cv_text,
        skills=["Microsoft Azure"],
    )

    requirement = {
        "skill": "Microsoft Azure",
        "minimum_years": 3,
        "required": True,
    }

    result = match_requirement(
        requirement,
        candidate_profile,
    )

    assert result["skill"] == "Microsoft Azure"
    assert result["status"] == "unknown"
    assert result["required"] is True


def test_match_requirement_matches_documented_skill_without_years_requirement():
    from src.services.candidate_profile import build_candidate_profile
    from src.services.job_matching import match_requirement

    cv_text = """
    Data og BI:
    Power BI, DAX, Power Query, datamodellering og SQL.
    """

    candidate_profile = build_candidate_profile(
        cv_text,
        skills=["Power BI"],
    )

    requirement = {
        "skill": "Power BI",
        "required": True,
    }

    result = match_requirement(
        requirement,
        candidate_profile,
    )

    assert result["skill"] == "Power BI"
    assert result["status"] == "matched"
    assert result["required"] is True


def test_match_requirement_marks_composite_skill_as_partial_when_part_is_documented():
    from src.services.job_matching import match_requirement

    requirement = {
        "skill": "database og dataforvaltning",
        "required": True,
    }

    candidate_profile = {
        "skills": {
            "database": {
                "status": "documented",
                "evidence": [
                    "Databaser og verktøy: SQLite, PostgreSQL, Git og GitHub."
                ],
                "evidence_types": [
                    "competence",
                ],
            },
            "dataforvaltning": {
                "status": "unknown",
                "evidence": None,
                "evidence_types": [],
            },
        }
    }

    result = match_requirement(
        requirement,
        candidate_profile,
    )

    assert result["skill"] == "database og dataforvaltning"
    assert result["status"] == "partial"
    assert result["required"] is True


def test_composite_database_requirement_uses_documented_component_evidence():
    from src.services.candidate_profile import (
        build_candidate_profile,
    )
    from src.services.job_matching import match_requirement

    cv_text = (
        "Databaser og verktøy: "
        "SQLite, PostgreSQL, Git, GitHub, testing og CI/CD."
    )

    requirement = {
        "skill": "database og dataforvaltning",
        "required": True,
    }

    candidate_profile = build_candidate_profile(
        cv_text,
        [
            requirement["skill"],
        ],
    )

    result = match_requirement(
        requirement,
        candidate_profile,
    )

    assert result["skill"] == "database og dataforvaltning"
    assert result["status"] == "partial"
    assert result["required"] is True

    assert (
        candidate_profile["skills"][
            "database og dataforvaltning"
        ]["status"]
        != "documented"
    )

    assert candidate_profile["skills"]["database"]["status"] == (
        "documented"
    )


def test_composite_database_requirement_without_database_evidence_remains_unknown():
    from src.services.candidate_profile import build_candidate_profile
    from src.services.job_matching import match_requirement

    skills = ["database og dataforvaltning"]
    profile = build_candidate_profile("Arbeid med SQL og Git.", skills)

    assert skills == ["database og dataforvaltning"]
    assert profile["skills"]["database"]["status"] == "unknown"
    assert match_requirement({"skill": skills[0]}, profile)["status"] == "unknown"


def test_job_ad_requirement_chain_matches_against_candidate_profile():
    from src.services.candidate_profile import build_candidate_profile
    from src.services.job_advertisement import structure_job_advertisement
    from src.services.job_matching import match_job_ad_requirements

    advertisement = """
    Stilling: Systemforvalter IT
    Arbeidsgiver: Eksempel AS
    Sted: Drammen

    Kvalifikasjoner:
    - Minimum 3 års erfaring med Microsoft Azure
    """

    cv_text = """
    Microsoft og sky:
    Microsoft Learn-opplæring innen Azure, Microsoft Entra ID
    og Microsoft 365.
    """

    job_ad = structure_job_advertisement(advertisement)

    candidate_profile = build_candidate_profile(
        cv_text,
        skills=["Microsoft Azure"],
    )

    result = match_job_ad_requirements(
        job_ad,
        candidate_profile,
    )

    assert result == [
        {
            "skill": "Microsoft Azure",
            "status": "unknown",
            "required": True,
        }
    ]


def test_summarize_structured_requirement_matches_for_professional_score():
    from src.services.job_matching import (
        summarize_requirement_matches,
    )

    matches = [
        {
            "skill": "Power BI",
            "status": "matched",
            "required": True,
        },
        {
            "skill": "Microsoft Azure",
            "status": "unknown",
            "required": True,
        },
    ]

    result = summarize_requirement_matches(matches)

    assert result == {
        "matched": ["Power BI"],
        "unknown": ["Microsoft Azure"],
    }


def test_summarize_requirement_matches_preserves_partial_matches():
    from src.services.job_matching import (
        summarize_requirement_matches,
    )

    matches = [
        {
            "skill": "SQL",
            "status": "matched",
            "required": True,
        },
        {
            "skill": "database og dataforvaltning",
            "status": "partial",
            "required": True,
        },
        {
            "skill": "ERP-løsninger",
            "status": "unknown",
            "required": True,
        },
    ]

    result = summarize_requirement_matches(matches)

    assert result == {
        "matched": ["SQL"],
        "partial": ["database og dataforvaltning"],
        "unknown": ["ERP-løsninger"],
    }


def test_structured_job_ad_uses_existing_professional_match_score():
    from src.job_agent import (
        calculate_professional_match,
        is_professional_match_known,
    )
    from src.services.candidate_profile import build_candidate_profile
    from src.services.job_advertisement import structure_job_advertisement
    from src.services.job_matching import (
        match_job_ad_requirements,
        summarize_requirement_matches,
    )

    advertisement = """
    Stilling: Dataanalytiker
    Arbeidsgiver: Eksempel AS

    Kvalifikasjoner:
    - Minimum 3 års erfaring med Microsoft Azure
    """

    cv_text = """
    Microsoft og sky:
    Microsoft Learn-opplæring innen Azure og Microsoft 365.
    """

    job_ad = structure_job_advertisement(advertisement)

    candidate_profile = build_candidate_profile(
        cv_text,
        skills=["Microsoft Azure"],
    )

    matches = match_job_ad_requirements(
        job_ad,
        candidate_profile,
    )

    requirement_match = summarize_requirement_matches(matches)

    score = calculate_professional_match(requirement_match)
    is_known = is_professional_match_known(requirement_match)

    assert score is None
    assert is_known is False


def test_evaluate_job_ad_detects_existing_job_in_database(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.execute(
        """
        INSERT INTO Jobs (
            Position,
            CompanyName,
            JobURL
        )
        VALUES (?, ?, ?)
        """,
        (
            "Systemforvalter IT",
            "Eksempel AS",
            "https://example.com/jobs/123",
        ),
    )
    db.commit()
    db.close()

    job_ad = {
        "position": "Systemforvalter IT",
        "company": "Eksempel AS",
        "url": "https://example.com/jobs/123",
        "requirements": [],
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
    )

    assert result["duplicate"] is True
    assert result["existing_job"]["match_type"] == "url"
    assert result["existing_job"]["job"]["Position"] == "Systemforvalter IT"
    assert result["existing_job"]["job"]["CompanyName"] == "Eksempel AS"


def test_evaluate_job_ad_marks_new_job_as_not_duplicate(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    job_ad = {
        "position": "Dataanalytiker",
        "company": "Eksempel AS",
        "url": "https://example.com/jobs/456",
        "requirements": [],
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
    )

    assert result["duplicate"] is False
    assert result["existing_job"] is None
    assert result["continue_evaluation"] is True


def test_evaluate_new_job_ad_matches_candidate_profile(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    job_ad = {
        "position": "Dataanalytiker",
        "company": "Eksempel AS",
        "url": "https://example.com/jobs/789",
        "requirements": [
            {
                "skill": "Power BI",
                "required": True,
            }
        ],
    }

    candidate_profile = {
        "skills": {
            "Power BI": {
                "status": "documented",
                "evidence": [
                    "Data og BI: Power BI, DAX og Power Query."
                ],
                "evidence_types": [
                    "competence"
                ],
            }
        }
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        candidate_profile=candidate_profile,
    )

    assert result["duplicate"] is False
    assert result["continue_evaluation"] is True
    assert result["requirement_matches"] == [
        {
            "skill": "Power BI",
            "status": "matched",
            "required": True,
        }
    ]


def test_evaluate_new_job_ad_calculates_professional_match(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    job_ad = {
        "position": "Dataanalytiker",
        "company": "Eksempel AS",
        "url": "https://example.com/jobs/999",
        "requirements": [
            {
                "skill": "Power BI",
                "required": True,
            }
        ],
    }

    candidate_profile = {
        "skills": {
            "Power BI": {
                "status": "documented",
                "evidence": [
                    "Data og BI: Power BI, DAX og Power Query."
                ],
                "evidence_types": [
                    "competence"
                ],
            }
        }
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        candidate_profile=candidate_profile,
    )

    assert result["professional_match"] == 30
    assert result["professional_match_known"] is True


def test_calculate_technology_communication_match_returns_full_score():
    from src.job_agent import (
        calculate_technology_communication_match,
    )

    job_ad = {
        "requirements": [
            {
                "skill": "Microsoft 365",
                "required": True,
            },
        ],
        "communication": [
            "teknisk veiledning",
            "opplæring av brukere",
        ],
    }

    score = calculate_technology_communication_match(job_ad)

    assert score == 5


def test_calculate_technology_communication_match_returns_zero_without_communication():
    from src.job_agent import (
        calculate_technology_communication_match,
    )

    job_ad = {
        "requirements": [
            {
                "skill": "Microsoft 365",
                "required": True,
            },
        ],
        "communication": [],
    }

    score = calculate_technology_communication_match(job_ad)

    assert score == 0


def test_structure_job_advertisement_extracts_communication():
    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    advertisement = """
    Stilling: Systemforvalter
    Arbeidsgiver: Eksempel AS

    Arbeidsoppgaver:
    - Teknisk veiledning og opplæring av brukere
    """

    result = structure_job_advertisement(advertisement)

    assert result["communication"] == [
        "Teknisk veiledning og opplæring av brukere"
    ]


def test_evaluate_new_job_ad_keeps_experience_requirement_unknown(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    job_ad = {
        "position": "Systemforvalter IT",
        "company": "Eksempel AS",
        "url": "https://example.com/jobs/azure",
        "requirements": [
            {
                "skill": "Microsoft Azure",
                "minimum_years": 3,
                "required": True,
            }
        ],
    }

    candidate_profile = {
        "skills": {
            "Microsoft Azure": {
                "status": "documented",
                "evidence": [
                    "Microsoft Learn-opplæring innen Azure."
                ],
                "evidence_types": [
                    "training"
                ],
            }
        }
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        candidate_profile=candidate_profile,
    )

    assert result["duplicate"] is False
    assert result["continue_evaluation"] is True

    assert result["requirement_matches"] == [
        {
            "skill": "Microsoft Azure",
            "status": "unknown",
            "required": True,
        }
    ]

    assert result["professional_match"] is None
    assert result["professional_match_known"] is False


def test_evaluate_job_ad_confidence_excludes_unknown_professional_match(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    job_ad = {
        "position": "Systemforvalter IT",
        "company": "Eksempel AS",
        "url": "https://example.com/jobs/confidence",
        "requirements": [
            {
                "skill": "Microsoft Azure",
                "minimum_years": 3,
                "required": True,
            }
        ],
    }

    candidate_profile = {
        "skills": {
            "Microsoft Azure": {
                "status": "documented",
                "evidence": [
                    "Microsoft Learn-opplæring innen Azure."
                ],
                "evidence_types": [
                    "training"
                ],
            }
        }
    }

    known_fields = {
        "requirements_match": True,
        "energy_match": True,
        "accommodation_potential": True,
        "commute": True,
        "career_value": True,
        "technology_communication": True,
        "deadline_priority": True,
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        candidate_profile=candidate_profile,
        known_fields=known_fields,
    )

    assert result["professional_match"] is None
    assert result["professional_match_known"] is False
    assert result["confidence_score"] == 55


def test_evaluate_new_job_ad_calculates_job_score(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    job_ad = {
        "position": "Dataanalytiker",
        "company": "Eksempel AS",
        "url": "https://example.com/jobs/score",
        "requirements": [
            {
                "skill": "Power BI",
                "required": True,
            }
        ],
    }

    candidate_profile = {
        "skills": {
            "Power BI": {
                "status": "documented",
                "evidence": [
                    "Data og BI: Power BI, DAX og Power Query."
                ],
                "evidence_types": [
                    "competence"
                ],
            }
        }
    }

    scores = {
        "requirements_match": 15,
        "energy_match": 12,
        "accommodation_potential": 8,
        "commute": 10,
        "career_value": 8,
        "technology_communication": 5,
        "deadline_priority": 5,
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        candidate_profile=candidate_profile,
        scores=scores,
    )

    assert result["professional_match"] == 30
    assert result["job_score"] == 93


@pytest.mark.parametrize(
    ("job_score", "expected_recommendation"),
    [
        (80, "SØK"),
        (79, "VURDER"),
        (60, "VURDER"),
        (59, "STYR UNNA"),
    ],
)
def test_recommend_job_from_score(
    job_score,
    expected_recommendation,
):
    from src.job_agent import recommend_job

    result = recommend_job(job_score)

    assert result == expected_recommendation


def test_recommend_job_does_not_return_apply_when_commute_exceeds_limit():
    from src.job_agent import recommend_job

    recommendation = recommend_job(
        job_score=90,
        commute_minutes=66,
    )

    assert recommendation != "SØK"


def test_recommend_job_can_return_apply_at_commute_limit():
    from src.job_agent import recommend_job

    recommendation = recommend_job(
        job_score=90,
        commute_minutes=65,
    )

    assert recommendation == "SØK"


def test_recommend_job_can_return_apply_when_commute_is_unknown():
    from src.job_agent import recommend_job

    recommendation = recommend_job(
        job_score=90,
        commute_minutes=None,
    )

    assert recommendation == "SØK"


def test_evaluate_job_ad_recommends_search_from_job_score(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    job_ad = {
        "position": "Dataanalytiker",
        "company": "Eksempel AS",
        "url": "https://example.com/jobs/recommend",
        "location": "Drammen",
        "deadline": "snarest mulig",
        "commute_minutes": 30,
        "required": ["Nyutdannede kan søke."],
        "requirements": [
            {
                "skill": "Power BI",
                "required": True,
            }
        ],
    }

    candidate_profile = {
        "skills": {
            "Power BI": {
                "status": "documented",
                "evidence": [
                    "Data og BI: Power BI, DAX og Power Query."
                ],
                "evidence_types": [
                    "competence"
                ],
            }
        }
    }

    scores = {
        "requirements_match": 15,
        "energy_match": 12,
        "accommodation_potential": 8,
        "commute": 10,
        "career_value": 8,
        "technology_communication": 5,
        "deadline_priority": 5,
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        candidate_profile=candidate_profile,
        scores=scores,
    )

    assert result["job_score"] == 93
    assert result["recommendation"] == "SØK"


def test_evaluate_job_ad_scores_only_known_criteria(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE Jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                JobURL TEXT
            )
            """
        )

    job_ad = {
        "position": "Systemforvalter",
        "company": "Example AS",
        "url": "job-url",
        "location": "Drammen",
        "required": ["Nyutdannede kan søke."],
        "deadline": date(2026, 12, 15),
        "commute_minutes": 45,
        "requirements": [
            {
                "skill": "Power BI",
                "required": True,
            }
        ],
        "communication": [
            "Opplæring og veiledning av brukere",
        ],
    }

    candidate_profile = {
        "skills": {
            "Power BI": {
                "status": "documented",
                "evidence": [
                    "Data og BI: Power BI, DAX og Power Query."
                ],
                "evidence_types": [
                    "competence",
                ],
            }
        }
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        candidate_profile=candidate_profile,
        today=date(2026, 12, 10),
    )

    assert result["professional_match"] == 30
    assert result["requirements_match"] == 15
    assert result["technology_communication"] == 5
    assert result["commute"] == 10
    assert result["deadline_priority"] == 5

    assert result["raw_score"] == 65
    assert result["known_weight"] == 65
    assert result["job_score"] == 100
    assert result["recommendation"] == "SØK"


def test_evaluate_job_ad_does_not_recommend_with_insufficient_known_weight(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE Jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                JobURL TEXT
            )
            """
        )

    job_ad = {
        "position": "Systemforvalter",
        "company": "Example AS",
        "url": "job-url",
        "requirements": [],
        "communication": [],
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        candidate_profile={"skills": {}},
    )

    assert result["raw_score"] == 0
    assert result["known_weight"] == 5
    assert result["job_score"] == 0
    assert result["recommendation"] is None


def test_evaluate_job_ad_reports_insufficient_known_weight(
    monkeypatch,
):
    from src.services import job_evaluation

    monkeypatch.setattr(
        job_evaluation,
        "find_existing_job",
        lambda *args, **kwargs: None,
    )
    job_ad = {
        "position": "Python Analyst",
        "company": "Example AS",
        "url": "https://example.test/jobs/python-analyst",
        "requirements": [
            {
                "skill": "Python",
                "required": True,
            }
        ],
        "communication": [
            "Opplæring og veiledning av brukere",
        ],
    }

    result = job_evaluation.evaluate_job_ad(
        job_ad,
        db_path=None,
        candidate_profile={
            "skills": {
                "Python": {
                    "status": "documented",
                    "evidence": ["Technical skills: Python"],
                }
            }
        },
    )

    assert result["raw_score"] == 50
    assert result["known_weight"] == 50
    assert result["job_score"] == 100
    assert result["recommendation"] is None
    assert result["recommendation_diagnostic"] == {
        "status": "withheld",
        "reason": "insufficient_known_weight",
        "unknown_inputs": ["commute", "deadline_priority"],
        "poor_inputs": [],
        "known_weight": 50,
        "minimum_known_weight": 60,
    }


def test_evaluate_job_ad_recommends_at_minimum_known_weight(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE Jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                JobURL TEXT
            )
            """
        )

    job_ad = {
        "position": "Systemforvalter",
        "company": "Example AS",
        "url": "job-url",
        "commute_minutes": 45,
        "requirements": [
            {
                "skill": "Power BI",
                "required": True,
            }
        ],
        "communication": [
            "Opplæring og veiledning av brukere",
        ],
    }

    candidate_profile = {
        "skills": {
            "Power BI": {
                "status": "documented",
                "evidence": [
                    "Data og BI: Power BI, DAX og Power Query."
                ],
                "evidence_types": [
                    "competence",
                ],
            }
        }
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        candidate_profile=candidate_profile,
    )

    assert result["raw_score"] == 60
    assert result["known_weight"] == 60
    assert result["job_score"] == 100
    assert result["recommendation"] == "VURDER"
    assert result["recommendation_diagnostic"]["reason"] == "unresolved_eligibility"


def test_evaluate_job_ad_does_not_recommend_apply_when_commute_exceeds_limit(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE Jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                JobURL TEXT
            )
            """
        )

    job_ad = {
        "position": "Power BI-rådgiver",
        "company": "Example AS",
        "location": "Oslo",
        "url": "https://example.com/jobs/power-bi",
        "commute_minutes": 66,
        "requirements": [
            {
                "skill": "Power BI",
                "required": True,
            },
        ],
    }

    candidate_profile = {
        "skills": {
            "Power BI": {
                "status": "documented",
                "evidence": [
                    "Data og BI: Power BI, DAX og Power Query."
                ],
                "evidence_types": [
                    "competence"
                ],
            }
        }
    }

    scores = {
        "requirements_match": 15,
        "energy_match": 12,
        "accommodation_potential": 8,
        "commute": 10,
        "career_value": 8,
        "technology_communication": 5,
        "deadline_priority": 5,
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        candidate_profile=candidate_profile,
        scores=scores,
    )

    assert result["job_score"] == 93
    assert result["commute"] == 0
    assert result["recommendation"] != "SØK"


def test_create_job_evaluate_tool_is_read_only(
    monkeypatch,
    tmp_path,
):
    import src.tools.job_agent_tool as job_tool_module

    observed = {}

    def fake_evaluate_job_ad(
        job_ad,
        db_path,
        candidate_profile=None,
        known_fields=None,
        scores=None,
    ):
        observed["job_ad"] = job_ad
        observed["db_path"] = db_path
        observed["candidate_profile"] = candidate_profile

        return {
            "duplicate": False,
            "job_score": 93,
            "confidence_score": 100,
            "recommendation": "SØK",
        }

    monkeypatch.setattr(
        job_tool_module,
        "evaluate_job_ad",
        fake_evaluate_job_ad,
    )

    tool = job_tool_module.create_job_evaluate_tool(
        db_path=tmp_path / "jobs.db",
    )

    assert tool.name == "job_evaluate"
    assert tool.read_only is True
    assert tool.controlled_execution is False


@pytest.mark.anyio
async def test_job_evaluate_tool_executes_through_registry(
    monkeypatch,
    tmp_path,
):
    import src.tools.job_agent_tool as job_tool_module
    from src.tools.registry import ToolRegistry

    observed = {}

    def fake_evaluate_job_ad(
        job_ad,
        db_path,
        candidate_profile=None,
        known_fields=None,
        scores=None,
    ):
        observed["job_ad"] = job_ad
        observed["db_path"] = db_path
        observed["candidate_profile"] = candidate_profile

        return {
            "duplicate": False,
            "job_score": 93,
            "confidence_score": 100,
            "recommendation": "SØK",
        }

    monkeypatch.setattr(
        job_tool_module,
        "evaluate_job_ad",
        fake_evaluate_job_ad,
    )

    db_path = tmp_path / "jobs.db"

    tool = job_tool_module.create_job_evaluate_tool(
        db_path=db_path,
    )

    registry = ToolRegistry()
    registry.register(tool)

    job_ad = {
        "position": "Dataanalytiker",
        "company": "Eksempel AS",
        "url": "https://example.com/jobs/123",
        "requirements": [
            {
                "skill": "Power BI",
                "required": True,
            }
        ],
    }

    candidate_profile = {
        "skills": {
            "Power BI": {
                "status": "documented",
                "evidence": [
                    "Data og BI: Power BI, DAX og Power Query."
                ],
                "evidence_types": [
                    "competence"
                ],
            }
        }
    }

    result = await registry.execute(
        "job_evaluate",
        {
            "job_ad": job_ad,
            "candidate_profile": candidate_profile,
        },
    )

    assert observed["job_ad"] == job_ad
    assert observed["db_path"] == db_path
    assert observed["candidate_profile"] == candidate_profile

    assert result == {
        "duplicate": False,
        "job_score": 93,
        "confidence_score": 100,
        "recommendation": "SØK",
    }


def test_job_agent_registry_is_isolated_from_project_tools(
    tmp_path,
):
    from src.tools import create_job_agent_tool_registry

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    assert "job_evaluate" in registry.names()

    assert "project_read_file" not in registry.names()
    assert "project_list_files" not in registry.names()
    assert "project_search_code" not in registry.names()
    assert "project_git_status" not in registry.names()
    assert "project_git_diff" not in registry.names()
    assert "project_run_tests" not in registry.names()


def test_job_agent_registry_does_not_expose_approval_endpoints_as_tools(
    tmp_path,
):
    from src.tools import create_job_agent_tool_registry

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    assert not any(
        "approval" in name.lower()
        or "confirmation" in name.lower()
        or "approve" in name.lower()
        for name in registry.names()
    )


def test_job_agent_registry_exposes_read_only_candidate_profile_tool(
    tmp_path,
    monkeypatch,
):
    import zipfile

    from src.tools import create_job_agent_tool_registry

    fake_cv_path = tmp_path / "candidate.docx"
    with zipfile.ZipFile(fake_cv_path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            "<document>Fake CV: Python and project management.</document>",
        )

    monkeypatch.setenv(
        "JOB_AGENT_CV_PATH",
        str(fake_cv_path),
    )

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    assert "job_get_candidate_profile" in registry.names()

    tool = registry.get("job_get_candidate_profile")

    assert tool.read_only is True
    assert tool.controlled_execution is False


@pytest.mark.anyio
async def test_job_get_candidate_profile_tool_reads_configured_cv(
    tmp_path,
    monkeypatch,
):
    import zipfile

    from src.tools import create_job_agent_tool_registry

    cv_path = tmp_path / "candidate.docx"
    document_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <w:document
        xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
        <w:body>
            <w:p><w:r><w:t>Python and SQL experience.</w:t></w:r></w:p>
            <w:p><w:r><w:t>Fullført bachelorgrad i informatikk.</w:t></w:r></w:p>
        </w:body>
    </w:document>
    """
    with zipfile.ZipFile(cv_path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            document_xml,
        )

    monkeypatch.setenv(
        "JOB_AGENT_CV_PATH",
        str(cv_path),
    )
    db_path = tmp_path / "jobs.db"
    registry = create_job_agent_tool_registry(db_path=db_path)

    result = await registry.execute(
        "job_get_candidate_profile",
        {
            "skills": [
                "Python",
                "Kubernetes",
            ],
        },
    )

    assert result == {
        "skills": {
            "Python": {
                "status": "documented",
                "evidence": [
                    "Python and SQL experience.",
                ],
                "evidence_types": [
                    "mention",
                ],
            },
            "Kubernetes": {
                "status": "unknown",
                "evidence": None,
                "evidence_types": [],
            },
        },
    }
    assert not db_path.exists()


@pytest.mark.anyio
async def test_job_get_candidate_profile_tool_discovers_skills_without_arguments(
    tmp_path,
    monkeypatch,
):
    import json
    import zipfile

    from src.tools import create_job_agent_tool_registry

    fake_cv_path = tmp_path / "fake-candidate.docx"
    fake_cv_text = (
        "Name: Private Test Candidate\n"
        "Email: private-candidate@example.test\n"
        "Profile marker: FAKE_CV_RAW_TEXT_DO_NOT_RETURN\n"
        "Skills: C#, ASP.NET, SQL, Python and Power BI."
    )
    document_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <w:document
        xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
        <w:body>
            <w:p><w:r><w:t>Name: Private Test Candidate</w:t></w:r></w:p>
            <w:p><w:r><w:t>Email: private-candidate@example.test</w:t></w:r></w:p>
            <w:p><w:r><w:t>Profile marker: FAKE_CV_RAW_TEXT_DO_NOT_RETURN</w:t></w:r></w:p>
            <w:p><w:r><w:t>Skills: C#, ASP.NET, SQL, Python and Power BI.</w:t></w:r></w:p>
        </w:body>
    </w:document>
    """
    with zipfile.ZipFile(fake_cv_path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            document_xml,
        )

    monkeypatch.setenv(
        "JOB_AGENT_CV_PATH",
        str(fake_cv_path),
    )
    db_path = tmp_path / "fake-jobs.db"
    registry = create_job_agent_tool_registry(db_path=db_path)
    tool = registry.get("job_get_candidate_profile")

    assert tool.read_only is True
    assert tool.controlled_execution is False

    profile = await registry.execute(
        "job_get_candidate_profile",
        {},
    )

    expected_skills = {
        "C#",
        "ASP.NET",
        "SQL",
        "Python",
        "Power BI",
    }
    assert expected_skills <= profile["skills"].keys()

    serialized_profile = json.dumps(profile)
    assert fake_cv_text not in serialized_profile
    assert "FAKE_CV_RAW_TEXT_DO_NOT_RETURN" not in serialized_profile
    assert "Private Test Candidate" not in serialized_profile
    assert "private-candidate@example.test" not in serialized_profile
    assert not db_path.exists()


@pytest.mark.anyio
async def test_job_get_candidate_profile_discovers_skills_from_norwegian_sections(
    tmp_path,
    monkeypatch,
):
    import json
    import zipfile

    from src.tools import create_job_agent_tool_registry

    fake_cv_path = tmp_path / "synthetic-candidate.docx"
    fake_cv_text = (
        "Name: Synthetic Test Candidate\n"
        "Email: synthetic-candidate@example.test\n"
        "KJERNEKOMPETANSE\n"
        "React og TypeScript og Python\n"
        "UTVALGTE PROSJEKTER\n"
        "Prosjekt: Django og SQL\n"
        "TEKNISK OVERSIKT\n"
        "React, TypeScript, Python, SQL og Django\n"
        "Private marker: SYNTHETIC_CV_ONLY\n"
    )
    document_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <w:document
        xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
        <w:body>
            <w:p><w:r><w:t>Name: Synthetic Test Candidate</w:t></w:r></w:p>
            <w:p><w:r><w:t>Email: synthetic-candidate@example.test</w:t></w:r></w:p>
            <w:p><w:r><w:t>KJERNEKOMPETANSE</w:t></w:r></w:p>
            <w:p><w:r><w:t>React og TypeScript og Python</w:t></w:r></w:p>
            <w:p><w:r><w:t>UTVALGTE PROSJEKTER</w:t></w:r></w:p>
            <w:p><w:r><w:t>Prosjekt: Django og SQL</w:t></w:r></w:p>
            <w:p><w:r><w:t>TEKNISK OVERSIKT</w:t></w:r></w:p>
            <w:p><w:r><w:t>React, TypeScript, Python, SQL og Django</w:t></w:r></w:p>
            <w:p><w:r><w:t>Private marker: SYNTHETIC_CV_ONLY</w:t></w:r></w:p>
        </w:body>
    </w:document>
    """
    with zipfile.ZipFile(fake_cv_path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            document_xml,
        )

    monkeypatch.setenv(
        "JOB_AGENT_CV_PATH",
        str(fake_cv_path),
    )
    db_path = tmp_path / "synthetic-jobs.db"
    registry = create_job_agent_tool_registry(db_path=db_path)

    profile = await registry.execute(
        "job_get_candidate_profile",
        {},
    )

    returned_skills = set(profile["skills"])
    expected_skills = {
        "React",
        "TypeScript",
        "Python",
        "SQL",
        "Django",
    }
    assert expected_skills <= returned_skills, (
        f"Actual returned skill names: {sorted(returned_skills)}"
    )
    assert "Ruby" not in returned_skills

    serialized_profile = json.dumps(profile)
    assert fake_cv_text not in serialized_profile
    assert "Synthetic Test Candidate" not in serialized_profile
    assert "synthetic-candidate@example.test" not in serialized_profile
    assert "SYNTHETIC_CV_ONLY" not in serialized_profile
    assert not db_path.exists()


@pytest.mark.anyio
async def test_job_get_candidate_profile_excludes_non_skill_cv_sections(
    tmp_path,
    monkeypatch,
):
    import json
    import zipfile

    from src.tools import create_job_agent_tool_registry

    fake_cv_path = tmp_path / "sectioned-candidate.docx"
    fake_cv_text = (
        "Name: Synthetic Section Candidate\n"
        "Email: section-candidate@example.test\n"
        "KJERNEKOMPETANSE\n"
        "Python, SQL\n"
        "UTVALGTE PROSJEKTER\n"
        "React, TypeScript\n"
        "ARBEIDSERFARING\n"
        "Drammen, 2010-d.d.\n"
        "UTDANNING\n"
        "Master i informatikk\n"
        "TEKNISK OVERSIKT\n"
        "Azure, Power BI\n"
        "SPRÅK\n"
        "Norsk, engelsk\n"
        "REFERANSER\n"
        "Oppgis på forespørsel.\n"
    )
    document_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <w:document
        xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
        <w:body>
            <w:p><w:r><w:t>Name: Synthetic Section Candidate</w:t></w:r></w:p>
            <w:p><w:r><w:t>Email: section-candidate@example.test</w:t></w:r></w:p>
            <w:p><w:r><w:t>KJERNEKOMPETANSE</w:t></w:r></w:p>
            <w:p><w:r><w:t>Python, SQL</w:t></w:r></w:p>
            <w:p><w:r><w:t>UTVALGTE PROSJEKTER</w:t></w:r></w:p>
            <w:p><w:r><w:t>React, TypeScript</w:t></w:r></w:p>
            <w:p><w:r><w:t>ARBEIDSERFARING</w:t></w:r></w:p>
            <w:p><w:r><w:t>Drammen, 2010-d.d.</w:t></w:r></w:p>
            <w:p><w:r><w:t>UTDANNING</w:t></w:r></w:p>
            <w:p><w:r><w:t>Master i informatikk</w:t></w:r></w:p>
            <w:p><w:r><w:t>TEKNISK OVERSIKT</w:t></w:r></w:p>
            <w:p><w:r><w:t>Azure, Power BI</w:t></w:r></w:p>
            <w:p><w:r><w:t>SPRÅK</w:t></w:r></w:p>
            <w:p><w:r><w:t>Norsk, engelsk</w:t></w:r></w:p>
            <w:p><w:r><w:t>REFERANSER</w:t></w:r></w:p>
            <w:p><w:r><w:t>Oppgis på forespørsel.</w:t></w:r></w:p>
        </w:body>
    </w:document>
    """
    with zipfile.ZipFile(fake_cv_path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            document_xml,
        )

    monkeypatch.setenv(
        "JOB_AGENT_CV_PATH",
        str(fake_cv_path),
    )
    db_path = tmp_path / "sectioned-jobs.db"
    registry = create_job_agent_tool_registry(db_path=db_path)

    profile = await registry.execute(
        "job_get_candidate_profile",
        {},
    )

    returned_skills = set(profile["skills"])
    expected_skills = {
        "Python",
        "SQL",
        "React",
        "TypeScript",
        "Azure",
        "Power BI",
    }
    assert expected_skills <= returned_skills, (
        f"Actual returned skills: {sorted(returned_skills)}"
    )

    excluded_entries = {
        "Drammen",
        "2010-d.d",
        "REFERANSER",
        "Oppgis på forespørsel",
    }
    assert excluded_entries.isdisjoint(returned_skills), (
        f"Non-skill entries returned: "
        f"{sorted(excluded_entries & returned_skills)}; "
        f"actual returned skills: {sorted(returned_skills)}"
    )

    serialized_profile = json.dumps(profile)
    assert fake_cv_text not in serialized_profile
    assert "Synthetic Section Candidate" not in serialized_profile
    assert "section-candidate@example.test" not in serialized_profile
    assert not db_path.exists()


@pytest.mark.anyio
async def test_job_get_candidate_profile_excludes_cv_text_from_skill_names(
    tmp_path,
    monkeypatch,
):
    import json
    import zipfile

    from src.tools import create_job_agent_tool_registry

    fake_cv_path = tmp_path / "precision-candidate.docx"
    fake_cv_text = (
        "KJERNEKOMPETANSE\n"
        "Python, SQL og React\n"
        "UTVALGTE PROSJEKTER\n"
        "Prosjekt: Kundeportal for datadrevet analyse\n"
        "Beskrivelse: Utviklet kundeportal for analyse og "
        "automatisert rapportering.\n"
        "https://github.com/synthetic-candidate/project\n"
        "TypeScript og ASP.NET\n"
        "TEKNISK OVERSIKT\n"
        "Azure, Power BI\n"
    )
    document_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <w:document
        xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
        <w:body>
            <w:p><w:r><w:t>KJERNEKOMPETANSE</w:t></w:r></w:p>
            <w:p><w:r><w:t>Python, SQL og React</w:t></w:r></w:p>
            <w:p><w:r><w:t>UTVALGTE PROSJEKTER</w:t></w:r></w:p>
            <w:p><w:r><w:t>Prosjekt: Kundeportal for datadrevet analyse</w:t></w:r></w:p>
            <w:p><w:r><w:t>Beskrivelse: Utviklet kundeportal for analyse og automatisert rapportering.</w:t></w:r></w:p>
            <w:p><w:r><w:t>https://github.com/synthetic-candidate/project</w:t></w:r></w:p>
            <w:p><w:r><w:t>TypeScript og ASP.NET</w:t></w:r></w:p>
            <w:p><w:r><w:t>TEKNISK OVERSIKT</w:t></w:r></w:p>
            <w:p><w:r><w:t>Azure, Power BI</w:t></w:r></w:p>
        </w:body>
    </w:document>
    """
    with zipfile.ZipFile(fake_cv_path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            document_xml,
        )

    monkeypatch.setenv(
        "JOB_AGENT_CV_PATH",
        str(fake_cv_path),
    )
    db_path = tmp_path / "precision-jobs.db"
    registry = create_job_agent_tool_registry(db_path=db_path)

    profile = await registry.execute(
        "job_get_candidate_profile",
        {},
    )

    returned_skills = set(profile["skills"])
    expected_skills = {
        "Python",
        "SQL",
        "React",
        "TypeScript",
        "ASP.NET",
        "Azure",
        "Power BI",
    }
    assert expected_skills <= returned_skills, (
        f"Actual returned skills: {sorted(returned_skills)}"
    )

    excluded_fragments = {
        "Kundeportal for datadrevet analyse",
        "Utviklet kundeportal for analyse",
        "automatisert rapportering",
    }
    assert excluded_fragments.isdisjoint(returned_skills), (
        f"CV text returned as skills: "
        f"{sorted(excluded_fragments & returned_skills)}; "
        f"actual returned skills: {sorted(returned_skills)}"
    )
    assert all(
        "github.com" not in skill.casefold()
        and "http" not in skill.casefold()
        for skill in returned_skills
    ), f"URL fragments returned as skills: {sorted(returned_skills)}"
    assert "Kubernetes" not in returned_skills
    assert fake_cv_text not in json.dumps(profile)
    assert not db_path.exists()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "cv_content",
    [
        None,
        b"not a DOCX file",
    ],
    ids=[
        "missing",
        "unreadable",
    ],
)
async def test_job_get_candidate_profile_tool_handles_unavailable_cv_safely(
    cv_content,
    tmp_path,
    monkeypatch,
):
    from src.tools import create_job_agent_tool_registry

    cv_path = tmp_path / "candidate.docx"
    if cv_content is not None:
        cv_path.write_bytes(cv_content)

    monkeypatch.setenv(
        "JOB_AGENT_CV_PATH",
        str(cv_path),
    )
    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    with pytest.raises(
        ValueError,
        match="Candidate CV is unavailable or unreadable",
    ) as exc_info:
        await registry.execute(
            "job_get_candidate_profile",
            {"skills": ["Python"]},
        )

    assert str(cv_path) not in str(exc_info.value)


def test_job_agent_registry_exposes_find_existing_job_tool(
    tmp_path,
):
    from src.tools import create_job_agent_tool_registry

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    assert "job_find_existing" in registry.names()

    tool = registry.get("job_find_existing")

    assert tool.read_only is True


@pytest.mark.anyio
async def test_job_agent_registry_finds_existing_jobs(tmp_path):
    import sqlite3

    from src.tools import create_job_agent_tool_registry

    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE
            )
            """
        )
        connection.executemany(
            "INSERT INTO jobs (JobID, Position, CompanyName) VALUES (?, ?, ?)",
            [
                (106, "Prosjektrådgiver", "Ruter"),
                (121, "Systemforvalter", "Ruter"),
                (122, "Utvikler", "Example AS"),
            ],
        )

    registry = create_job_agent_tool_registry(db_path=db_path)
    result = await registry.execute(
        "job_find_existing",
        {"query": "Ruter"},
    )

    assert [job["JobID"] for job in result["jobs"]] == [121, 106]
    assert all(job["Applied"] == 0 for job in result["jobs"])


@pytest.mark.anyio
async def test_job_agent_finds_existing_job_by_job_id(tmp_path):
    import sqlite3

    from src.tools import create_job_agent_tool_registry

    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs (JobID, Position, CompanyName)
            VALUES (?, ?, ?)
            """,
            (
                118,
                "Utvikler - agentisk KI og plattform",
                "Vygruppen",
            ),
        )

    registry = create_job_agent_tool_registry(db_path=db_path)
    result = await registry.execute(
        "job_find_existing",
        {"query": "118"},
    )

    assert len(result["jobs"]) == 1
    assert result["jobs"][0]["JobID"] == 118
    assert result["jobs"][0]["Position"] == (
        "Utvikler - agentisk KI og plattform"
    )
    assert result["jobs"][0]["CompanyName"] == "Vygruppen"


@pytest.mark.anyio
async def test_job_agent_finds_existing_job_by_prefixed_job_id(tmp_path):
    import sqlite3

    from src.tools import create_job_agent_tool_registry

    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs (JobID, Position, CompanyName)
            VALUES (?, ?, ?)
            """,
            (
                117,
                "IT-konsulent på IT Servicesenter",
                "Coop",
            ),
        )

    registry = create_job_agent_tool_registry(db_path=db_path)
    result = await registry.execute(
        "job_find_existing",
        {"query": "JobID 117"},
    )

    assert len(result["jobs"]) == 1
    assert result["jobs"][0]["JobID"] == 117
    assert result["jobs"][0]["Position"] == (
        "IT-konsulent på IT Servicesenter"
    )
    assert result["jobs"][0]["CompanyName"] == "Coop"


@pytest.mark.anyio
async def test_job_agent_finds_existing_job_by_position_and_company(
    tmp_path,
):
    import sqlite3

    from src.tools import create_job_agent_tool_registry

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE
            )
            """
        )
        connection.executemany(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName
            )
            VALUES (?, ?, ?)
            """,
            [
                (
                    99,
                    "Analytics Engineer",
                    "Coop Norge SA",
                ),
                (
                    117,
                    "IT-konsulent på IT Servicesenter",
                    "Coop",
                ),
            ],
        )

    registry = create_job_agent_tool_registry(
        db_path=db_path,
    )

    result = await registry.execute(
        "job_find_existing",
        {
            "position": "Analytics Engineer",
            "company": "Coop Norge SA",
        },
    )

    assert [
        job["JobID"]
        for job in result["jobs"]
    ] == [99]


@pytest.mark.anyio
async def test_job_agent_finds_and_marks_job_with_write_approval(tmp_path):
    import sqlite3

    from src.tools import create_job_agent_tool_registry
    from src.tools.registry import ToolRegistryError

    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE,
                Notes TEXT,
                Priority TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs (JobID, Position, CompanyName, Deadline)
            VALUES (?, ?, ?, ?)
            """,
            (106, "Systemforvalter", "Ruter", "2026-12-11"),
        )

    registry = create_job_agent_tool_registry(db_path=db_path)
    matches = await registry.execute("job_find_existing", {"query": "Ruter"})
    assert [job["JobID"] for job in matches["jobs"]] == [106]

    arguments = {"job_id": 106, "date_applied": "2026-12-10"}
    with pytest.raises(ToolRegistryError, match="write approval"):
        await registry.execute("job_mark_as_applied", arguments)

    queue = await registry.execute("job_get_action_queue", {"today": "2026-12-10"})
    assert [job["JobID"] for job in queue["jobs"]] == [106]

    updated = await registry.execute(
        "job_mark_as_applied", arguments, allow_write=True,
    )
    assert updated == {
        "JobID": 106,
        "Applied": 1,
        "Status": "Søkt",
        "DateApplied": "2026-12-10",
    }

    queue = await registry.execute("job_get_action_queue", {"today": "2026-12-11"})
    assert queue["jobs"] == []


def test_job_agent_registry_exposes_mark_job_as_applied_tool(
    tmp_path,
):
    from src.tools import create_job_agent_tool_registry

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    assert "job_mark_as_applied" in registry.names()


def test_job_agent_registry_exposes_add_job_candidate_tool(
    tmp_path,
):
    from src.tools import create_job_agent_tool_registry

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    assert "job_add_candidate" in registry.names()


def test_job_agent_registry_exposes_action_queue_tool(
    tmp_path,
):
    from src.tools import create_job_agent_tool_registry

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    assert "job_get_action_queue" in registry.names()


def test_job_agent_registry_includes_find_advertisement(tmp_path):
    from src.tools import create_job_agent_tool_registry

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    assert "job_find_advertisement" in registry.names()


def test_job_agent_registry_includes_verify_advertisement(tmp_path):
    from src.tools import create_job_agent_tool_registry

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    assert "job_verify_advertisement" in registry.names()


@pytest.mark.parametrize("enabled", [False, True])
def test_job_find_advertisement_tool_uses_more_search_results_by_default(
    monkeypatch, enabled,
):
    import src.tools.job_agent_tool as module

    monkeypatch.setenv("JOBAGENT_READONLY_NETWORK_ENABLED", str(enabled).lower())
    observed = {}

    def fake_job_search_service(max_results=5):
        observed["max_results"] = max_results

    monkeypatch.setattr(
        module,
        "create_job_search_service" if enabled else "WebSearchService",
        fake_job_search_service,
    )

    module.create_job_find_advertisement_tool(
        search_service=None,
    )

    assert observed["max_results"] == 10


@pytest.mark.anyio
async def test_job_verify_advertisement_rejects_invalid_page_content():
    from src.tools.job_agent_tool import (
        create_job_verify_advertisement_tool,
    )

    class FakePage:
        title = "FINN"
        url = "https://www.finn.no/job/ad/482308159"
        snapshot = (
            '{"browser-warning":{"content":"Hei"},'
            '"onboarding.dialog":{"content":{}}}'
        )

    class FakePageReader:
        async def read_page(self, url):
            return FakePage()

    tool = create_job_verify_advertisement_tool(
        page_reader=FakePageReader(),
    )

    result = await tool.handler(
        url="https://www.finn.no/job/ad/482308159",
    )

    assert result == {
        "verified": False,
        "url": "https://www.finn.no/job/ad/482308159",
        "reason": (
            "Page does not contain verifiable "
            "job advertisement content"
        ),
    }


@pytest.mark.anyio
async def test_job_verify_advertisement_returns_structured_valid_ad():
    from src.tools.job_agent_tool import (
        create_job_verify_advertisement_tool,
    )

    class FakePage:
        title = "Example job"
        url = "https://example.com/jobs/123"
        snapshot = """
        Stilling: Systemforvalter
        Arbeidsgiver: Example AS
        Vi søker en systemforvalter som skal arbeide
        med forvaltning og videreutvikling av systemer.
        """

    class FakePageReader:
        async def read_page(self, url):
            return FakePage()

    tool = create_job_verify_advertisement_tool(
        page_reader=FakePageReader(),
    )

    result = await tool.handler(
        url="https://example.com/jobs/123",
    )

    assert result["verified"] is True
    assert result["url"] == "https://example.com/jobs/123"
    assert result["job_ad"]["position"] == "Systemforvalter"
    assert "snapshot" not in result


@pytest.mark.anyio
async def test_job_find_advertisement_tool_returns_preferred_vy_ad(
    tmp_path,
):
    from src.tools import create_job_agent_tool_registry
    from src.web_search import WebSearchResult

    class FakeSearchService:
        def search(self, query, time_range=None):
            return [
                WebSearchResult(
                    title="Ledige stillinger i Vy",
                    url=(
                        "https://www.vy.no/vygruppen/"
                        "karriere-i-vy/ledige-stillinger"
                    ),
                    content="Ledige stillinger hos Vygruppen",
                ),
                WebSearchResult(
                    title=(
                        "Utvikler innen agentisk KI og "
                        "plattform - FINN.no"
                    ),
                    url="https://www.finn.no/job/ad/482308159",
                    content=(
                        "Vygruppen Utvikler innen agentisk "
                        "KI og plattform"
                    ),
                ),
            ]

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
        search_service=FakeSearchService(),
    )

    result = await registry.execute(
        "job_find_advertisement",
        {
            "position": "Utvikler innen agentisk KI og plattform",
            "company": "Vygruppen",
        },
    )

    assert result["preferred"]["url"] == (
        "https://www.finn.no/job/ad/482308159"
    )


@pytest.mark.anyio
async def test_job_find_advertisement_prefers_exact_ous_fullstack_ad(
    tmp_path,
):
    from src.tools import create_job_agent_tool_registry
    from src.web_search import WebSearchResult

    expected_url = (
        "https://arbeidsplassen.nav.no/stillinger/stilling/"
        "42beab7f-afb3-49f9-9b9d-e02cac2bb232"
    )

    class FakeSearchService:
        def search(self, query, time_range=None):
            return [
                WebSearchResult(
                    title=(
                        "Fullstackutvikler (ingeniør) "
                        "- arbeidsplassen.no"
                    ),
                    url=(
                        "https://arbeidsplassen.nav.no/"
                        "stillinger/stilling/"
                        "d9236053-10a1-4014-9287-c5e55f69c9c3"
                    ),
                    content=(
                        "Institutt for kreftgenetikk og informatikk, "
                        "Oslo Universitetssykehus HF"
                    ),
                ),
                WebSearchResult(
                    title="Fullstackutvikler - arbeidsplassen.no",
                    url=expected_url,
                    content=(
                        "Oslo universitetssykehus HF "
                        "Informasjonssikkerhet"
                    ),
                ),
            ]

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
        search_service=FakeSearchService(),
    )

    result = await registry.execute(
        "job_find_advertisement",
        {
            "position": "Fullstackutvikler",
            "company": "Oslo universitetssykehus",
        },
    )

    assert result["preferred"]["url"] == expected_url


def test_preferred_advertisement_url_is_selected_for_verification():
    from src.job_agent import get_preferred_advertisement_url

    preferred_url = (
        "https://arbeidsplassen.nav.no/stillinger/stilling/"
        "42beab7f-afb3-49f9-9b9d-e02cac2bb232"
    )
    alternative_url = (
        "https://arbeidsplassen.nav.no/stillinger/stilling/"
        "d9236053-10a1-4014-9287-c5e55f69c9c3"
    )

    advertisement = {
        "preferred": {
            "title": "Fullstackutvikler",
            "url": preferred_url,
        },
        "alternatives": [
            {
                "title": "Fullstackutvikler (ingeniør)",
                "url": alternative_url,
            }
        ],
    }

    assert (
        get_preferred_advertisement_url(advertisement)
        == preferred_url
    )


def test_job_agent_registry_includes_ego_read_page(tmp_path):
    from src.tools import create_job_agent_tool_registry

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    assert "ego_read_page" in registry.names()


def test_job_get_action_queue_tool_is_read_only(
    tmp_path,
):
    from src.tools import create_job_agent_tool_registry

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    tool = registry.get("job_get_action_queue")

    assert tool.read_only is True


@pytest.mark.anyio
async def test_job_agent_registry_executes_action_queue(
    tmp_path,
):
    import sqlite3

    from src.tools import create_job_agent_tool_registry

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.executemany(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    118,
                    "Utvikler - agentisk KI og plattform",
                    "Vygruppen",
                    None,
                    0,
                    "Vurderes",
                    "Søknadsfrist: Snarest.",
                    "Høy",
                ),
                (
                    120,
                    "Systemforvalter",
                    "Example AS",
                    "2026-12-10",
                    0,
                    "Vurderes",
                    None,
                    "Høy",
                ),
                (
                    116,
                    "End User Support Analyst",
                    "Clarksons Norway AS",
                    "2026-12-09",
                    1,
                    "Søkt",
                    None,
                    "Høy",
                ),
            ],
        )

    registry = create_job_agent_tool_registry(
        db_path=db_path,
    )

    result = await registry.execute(
        "job_get_action_queue",
        {
            "today": "2026-12-08",
        },
    )

    assert [
        job["JobID"]
        for job in result["jobs"]
    ] == [
        118,
        120,
    ]


def test_job_mark_as_applied_tool_is_not_read_only(
    tmp_path,
):
    from src.tools import create_job_agent_tool_registry

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    tool = registry.get("job_mark_as_applied")

    assert tool.read_only is False


def test_job_mark_as_applied_tool_is_controlled_execution(
    tmp_path,
):
    from src.tools import create_job_agent_tool_registry

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    tool = registry.get("job_mark_as_applied")

    assert tool.controlled_execution is True


def test_job_add_candidate_tool_is_not_read_only(
    tmp_path,
):
    from src.tools import create_job_agent_tool_registry

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    tool = registry.get("job_add_candidate")

    assert tool.read_only is False


@pytest.mark.anyio
async def test_job_mark_as_applied_requires_write_approval(
    tmp_path,
):
    import pytest

    from src.tools import create_job_agent_tool_registry
    from src.tools.registry import ToolRegistryError

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    with pytest.raises(
        ToolRegistryError,
        match="write approval",
    ):
        await registry.execute(
            "job_mark_as_applied",
            {
                "job_id": 116,
                "date_applied": "2026-12-07",
            },
        )


@pytest.mark.anyio
async def test_job_add_candidate_requires_write_approval(
    tmp_path,
):
    import pytest

    from src.tools import create_job_agent_tool_registry
    from src.tools.registry import ToolRegistryError

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    with pytest.raises(
        ToolRegistryError,
        match="write approval",
    ):
        await registry.execute(
            "job_add_candidate",
            {
                "position": "Utvikler - agentisk KI og plattform",
                "company_name": "Vygruppen",
                "location": "Oslo",
                "job_url": "https://example.com/jobs/vy-agentisk-ki",
            },
        )


@pytest.mark.anyio
async def test_job_agent_registry_adds_candidate_with_write_approval(
    tmp_path,
):
    import sqlite3

    from src.tools import create_job_agent_tool_registry

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes'
            )
            """
        )

    registry = create_job_agent_tool_registry(
        db_path=db_path,
    )

    result = await registry.execute(
        "job_add_candidate",
        {
            "position": "Utvikler - agentisk KI og plattform",
            "company_name": "Vygruppen",
            "location": "Oslo",
            "job_url": "https://example.com/jobs/vy-agentisk-ki",
        },
        allow_write=True,
    )

    with sqlite3.connect(db_path) as connection:
        row = connection.execute(
            """
            SELECT
                Position,
                CompanyName,
                Applied,
                Status
            FROM jobs
            WHERE JobID = ?
            """,
            (result["JobID"],),
        ).fetchone()

    assert row == (
        "Utvikler - agentisk KI og plattform",
        "Vygruppen",
        0,
        "Vurderes",
    )
    assert result["Applied"] == 0
    assert result["Status"] == "Vurderes"


@pytest.mark.anyio
async def test_job_agent_registry_marks_job_as_applied(
    tmp_path,
):
    import sqlite3

    from src.tools import create_job_agent_tool_registry

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Applied,
                Status
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                116,
                "End User Support Analyst",
                "Clarksons Norway AS",
                0,
                "Vurderes",
            ),
        )

    registry = create_job_agent_tool_registry(
        db_path=db_path,
    )

    result = await registry.execute(
        "job_mark_as_applied",
        {
            "job_id": 116,
            "date_applied": "2026-12-07",
        },
        allow_write=True,
    )

    with sqlite3.connect(db_path) as connection:
        row = connection.execute(
            """
            SELECT Applied, Status, DateApplied
            FROM jobs
            WHERE JobID = ?
            """,
            (116,),
        ).fetchone()

    assert row == (1, "Søkt", "2026-12-07")
    assert result == {
        "JobID": 116,
        "Applied": 1,
        "Status": "Søkt",
        "DateApplied": "2026-12-07",
    }


def test_evaluate_new_job_ad_builds_candidate_profile_from_configured_cv(
    tmp_path,
    monkeypatch,
):
    import sqlite3
    import zipfile

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    cv_path = tmp_path / "cv.docx"

    document_xml = """\
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document
    xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
    <w:body>
        <w:p>
            <w:r>
                <w:t>Data og BI: Power BI</w:t>
            </w:r>
        </w:p>
    </w:body>
</w:document>
"""

    with zipfile.ZipFile(cv_path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            document_xml,
        )

    monkeypatch.setenv(
        "JOB_AGENT_CV_PATH",
        str(cv_path),
    )

    job_ad = {
        "position": "BI-konsulent",
        "company": "Eksempel AS",
        "url": "https://example.com/jobs/bi",
        "requirements": [
            {
                "skill": "Power BI",
                "required": True,
            },
        ],
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
    )

    assert result["duplicate"] is False
    assert result["continue_evaluation"] is True
    assert result["requirement_matches"] == [
        {
            "skill": "Power BI",
            "status": "matched",
            "required": True,
        },
    ]
    assert result["professional_match"] == 30
    assert result["professional_match_known"] is True


def test_structured_job_ad_scores_technology_and_communication():
    from src.job_agent import (
        calculate_technology_communication_match,
    )
    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    advertisement = """
    Stilling: Systemforvalter
    Arbeidsgiver: Eksempel AS

    Arbeidsoppgaver:
    - Teknisk veiledning og opplæring av brukere

    Kvalifikasjoner:
    - Minimum 2 års erfaring med Microsoft 365
    """

    job_ad = structure_job_advertisement(advertisement)

    score = calculate_technology_communication_match(job_ad)

    assert score == 5


def test_evaluate_job_ad_calculates_technology_communication_score(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    job_ad = {
        "position": "Systemforvalter",
        "company": "Eksempel AS",
        "url": "https://example.com/systemforvalter",
        "requirements": [
            {
                "skill": "Microsoft 365",
                "required": True,
            },
        ],
        "communication": [
            "Teknisk veiledning og opplæring av brukere",
        ],
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
    )

    assert result["duplicate"] is False
    assert result["technology_communication"] == 5


def test_calculate_deadline_priority_returns_full_score_with_five_days_left():
    from datetime import date

    from src.job_agent import calculate_deadline_priority

    job = {
        "deadline": date(2026, 12, 12),
    }

    score = calculate_deadline_priority(
        job,
        today=date(2026, 12, 7),
    )

    assert score == 5


def test_calculate_deadline_priority_returns_zero_with_eight_days_left():
    from datetime import date

    from src.job_agent import calculate_deadline_priority

    job = {
        "deadline": date(2026, 12, 13),
    }

    score = calculate_deadline_priority(
        job,
        today=date(2026, 12, 5),
    )

    assert score == 0


def test_calculate_deadline_priority_returns_none_without_deadline():
    from datetime import date

    from src.job_agent import calculate_deadline_priority

    job = {}

    score = calculate_deadline_priority(
        job,
        today=date(2026, 12, 5),
    )

    assert score is None


def test_evaluate_job_ad_calculates_deadline_priority(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    job_ad = {
        "position": "Systemforvalter",
        "company": "Eksempel AS",
        "url": "https://example.com/systemforvalter",
        "deadline": date(2026, 12, 10),
        "requirements": [],
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        today=date(2026, 12, 5),
    )

    assert result["duplicate"] is False
    assert result["deadline_priority"] == 5


def test_evaluate_job_ad_keeps_deadline_priority_unknown_without_deadline(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    job_ad = {
        "position": "Systemforvalter",
        "company": "Eksempel AS",
        "url": "https://example.com/systemforvalter-no-deadline",
        "requirements": [],
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        today=date(2026, 12, 5),
    )

    assert result["deadline_priority"] is None


def test_calculate_commute_score_returns_full_score_for_45_minutes():
    from src.job_agent import calculate_commute_score

    job = {
        "commute_minutes": 45,
    }

    score = calculate_commute_score(job)

    assert score == 10


def test_calculate_commute_score_returns_full_score_for_60_minutes():
    from src.job_agent import calculate_commute_score

    job = {
        "commute_minutes": 60,
    }

    score = calculate_commute_score(job)

    assert score == 10


def test_calculate_commute_score_returns_zero_for_66_minutes():
    from src.job_agent import calculate_commute_score

    job = {
        "commute_minutes": 66,
    }

    score = calculate_commute_score(job)

    assert score == 0


def test_calculate_commute_score_returns_none_without_commute_minutes():
    from src.job_agent import calculate_commute_score

    job = {}

    score = calculate_commute_score(job)

    assert score is None


@pytest.mark.parametrize(
    ("travel_minutes", "expected"),
    [
        (65, "God"),
        (66, "For lang"),
    ],
)
def test_calculate_public_transport_match_uses_65_minute_limit(
    travel_minutes,
    expected,
):
    from src.job_agent import calculate_public_transport_match

    result = calculate_public_transport_match(
        travel_minutes=travel_minutes,
        max_minutes=65,
    )

    assert result == expected


def test_calculate_public_transport_match_returns_unresolved_when_unknown():
    from src.job_agent import calculate_public_transport_match

    result = calculate_public_transport_match(
        travel_minutes=None,
    )

    assert result == "Uavklart"


def test_evaluate_job_ad_calculates_commute_score(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    job_ad = {
        "position": "Systemforvalter",
        "company": "Eksempel AS",
        "url": "https://example.com/systemforvalter-commute",
        "commute_minutes": 45,
        "requirements": [],
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
    )

    assert result["duplicate"] is False
    assert result["commute"] == 10


def test_evaluate_job_ad_keeps_commute_unknown_without_commute_minutes(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    job_ad = {
        "position": "Systemforvalter",
        "company": "Eksempel AS",
        "url": "https://example.com/systemforvalter-no-commute",
        "requirements": [],
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
    )

    assert result["commute"] is None


def test_calculate_requirements_match_returns_full_score_when_all_matched():
    from src.job_agent import calculate_requirements_match

    requirement_match = {
        "matched": [
            "Power BI",
            "Microsoft 365",
            "SQL",
        ],
        "unknown": [],
    }

    score = calculate_requirements_match(
        requirement_match,
    )

    assert score == 15


def test_calculate_requirements_match_returns_none_when_all_unknown():
    from src.job_agent import calculate_requirements_match

    requirement_match = {
        "matched": [],
        "unknown": [
            "Kubernetes",
            "Terraform",
        ],
    }

    score = calculate_requirements_match(
        requirement_match,
    )

    assert score is None


def test_calculate_requirements_match_returns_none_when_any_requirement_is_unknown():
    from src.job_agent import calculate_requirements_match

    requirement_match = {
        "matched": [
            "Power BI",
            "SQL",
        ],
        "unknown": [
            "Kubernetes",
        ],
    }

    score = calculate_requirements_match(
        requirement_match,
    )

    assert score is None


def test_evaluate_job_ad_calculates_requirements_match(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    job_ad = {
        "position": "BI-konsulent",
        "company": "Eksempel AS",
        "url": "https://example.com/bi-requirements-match",
        "requirements": [
            {
                "skill": "Power BI",
                "required": True,
            },
            {
                "skill": "SQL",
                "required": True,
            },
        ],
    }

    candidate_profile = {
        "skills": {
            "Power BI": {
                "status": "documented",
                "evidence": ["Data og BI: Power BI"],
                "evidence_types": ["competence"],
            },
            "SQL": {
                "status": "documented",
                "evidence": ["Data og BI: SQL"],
                "evidence_types": ["competence"],
            },
        },
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        candidate_profile=candidate_profile,
    )

    assert result["duplicate"] is False
    assert result["requirements_match"] == 15


def test_evaluate_job_ad_keeps_requirements_match_unknown_when_all_unknown(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    job_ad = {
        "position": "Skykonsulent",
        "company": "Eksempel AS",
        "url": "https://example.com/unknown-requirements",
        "requirements": [
            {
                "skill": "Kubernetes",
                "required": True,
            },
        ],
    }

    candidate_profile = {
        "skills": {
            "Kubernetes": {
                "status": "unknown",
                "evidence": None,
                "evidence_types": [],
            },
        },
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        candidate_profile=candidate_profile,
    )

    assert result["requirements_match"] is None


def test_evaluate_job_ad_confidence_excludes_unknown_requirements_match(
    tmp_path,
):
    import sqlite3

    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    job_ad = {
        "position": "BI-konsulent",
        "company": "Eksempel AS",
        "url": "https://example.com/partial-requirements",
        "requirements": [
            {
                "skill": "Power BI",
                "required": True,
            },
            {
                "skill": "Kubernetes",
                "required": True,
            },
        ],
    }

    candidate_profile = {
        "skills": {
            "Power BI": {
                "status": "documented",
                "evidence": ["Data og BI: Power BI"],
                "evidence_types": ["competence"],
            },
            "Kubernetes": {
                "status": "unknown",
                "evidence": None,
                "evidence_types": [],
            },
        },
    }

    known_fields = {
        "requirements_match": True,
        "energy_match": True,
        "accommodation_potential": True,
        "commute": True,
        "career_value": True,
        "technology_communication": True,
        "deadline_priority": True,
    }

    result = evaluate_job_ad(
        job_ad,
        db_path=db_path,
        candidate_profile=candidate_profile,
        known_fields=known_fields,
    )

    assert result["requirements_match"] is None
    assert result["requirements_match_known"] is False
    assert result["confidence_score"] == 55


def test_requirements_match_is_known_when_no_unknown_requirements():
    from src.job_agent import is_requirements_match_known

    requirement_match = {
        "matched": [
            "Power BI",
            "SQL",
        ],
        "unknown": [],
    }

    is_known = is_requirements_match_known(
        requirement_match,
    )

    assert is_known is True


def test_create_web_search_tool_has_expected_name():
    from src.tools.web_search_tool import (
        WEB_SEARCH_TOOL_NAME,
        create_web_search_tool,
    )

    tool = create_web_search_tool()

    assert WEB_SEARCH_TOOL_NAME == "web_search"
    assert tool.name == "web_search"


@pytest.mark.anyio
async def test_web_search_tool_executes_injected_search_service():
    from src.tools.registry import ToolRegistry
    from src.tools.web_search_tool import create_web_search_tool
    from src.web_search import WebSearchResult

    class FakeWebSearchService:
        def __init__(self):
            self.queries = []

        def search(
            self,
            query: str,
            time_range=None,
        ):
            self.queries.append(query)

            return [
                WebSearchResult(
                    title="Junior IT System Engineer",
                    url="https://example.com/jobs/123",
                    content=(
                        "Microsoft 365, Azure, "
                        "Entra ID and Intune"
                    ),
                )
            ]

    search_service = FakeWebSearchService()

    tool = create_web_search_tool(
        search_service=search_service,
    )

    registry = ToolRegistry()
    registry.register(tool)

    result = await registry.execute(
        "web_search",
        {
            "query": "junior Microsoft 365 Azure Oslo",
        },
    )

    assert search_service.queries == [
        "junior Microsoft 365 Azure Oslo",
    ]

    assert result == {
        "query": "junior Microsoft 365 Azure Oslo",
        "results": [
            {
                "title": "Junior IT System Engineer",
                "url": "https://example.com/jobs/123",
                "content": (
                    "Microsoft 365, Azure, "
                    "Entra ID and Intune"
                ),
            }
        ],
    }


def test_job_agent_registry_includes_web_search(tmp_path):
    from src.tools import create_job_agent_tool_registry

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
    )

    assert "job_evaluate" in registry.names()
    assert "web_search" in registry.names()


@pytest.mark.anyio
async def test_web_search_tool_ranks_results_before_returning_them():
    from src.tools.registry import ToolRegistry
    from src.tools.web_search_tool import create_web_search_tool
    from src.web_search import WebSearchResult

    class FakeWebSearchService:
        def search(self, query: str, time_range=None):
            return [
                WebSearchResult(
                    title="Ledige stillinger i Vy",
                    url=(
                        "https://www.vy.no/vygruppen/"
                        "karriere-i-vy/ledige-stillinger"
                    ),
                    content="Karriere og ledige stillinger i Vygruppen",
                ),
                WebSearchResult(
                    title=(
                        "Utvikler innen agentisk KI og "
                        "plattform - FINN.no"
                    ),
                    url="https://www.finn.no/job/ad/482308159",
                    content=(
                        "Vygruppen Utvikler innen agentisk "
                        "KI og plattform"
                    ),
                ),
            ]

    tool = create_web_search_tool(
        search_service=FakeWebSearchService(),
    )

    registry = ToolRegistry()
    registry.register(tool)

    result = await registry.execute(
        "web_search",
        {
            "query": (
                "Utvikler innen agentisk KI "
                "og plattform Vygruppen"
            ),
        },
    )

    assert result["results"][0]["url"] == (
        "https://www.finn.no/job/ad/482308159"
    )


@pytest.mark.anyio
async def test_job_agent_registry_executes_injected_web_search_service(
    tmp_path,
):
    from src.tools import create_job_agent_tool_registry
    from src.web_search import WebSearchResult

    class FakeWebSearchService:
        def search(
            self,
            query: str,
            time_range=None,
        ):
            return [
                WebSearchResult(
                    title="Junior IT System Engineer",
                    url="https://example.com/jobs/123",
                    content="Microsoft 365 and Azure",
                )
            ]

    registry = create_job_agent_tool_registry(
        db_path=tmp_path / "jobs.db",
        search_service=FakeWebSearchService(),
    )

    result = await registry.execute(
        "web_search",
        {
            "query": "junior Microsoft 365 Azure Oslo",
        },
    )

    assert result == {
        "query": "junior Microsoft 365 Azure Oslo",
        "results": [
            {
                "title": "Junior IT System Engineer",
                "url": "https://example.com/jobs/123",
                "content": "Microsoft 365 and Azure",
            }
        ],
    }


def test_build_job_search_queries_without_locations():
    from src.job_agent import build_job_search_queries

    profile = {
        "preferred_roles": [
            "applikasjonsforvalter",
            "systemforvalter",
            "IT-systemforvalter",
            "Power BI",
        ],
        "preferred_locations": [
            "Drammen",
            "Asker",
            "Oslo",
        ],
    }

    queries = build_job_search_queries(
        profile,
        include_locations=False,
    )

    assert queries == [
        "applikasjonsforvalter",
        "systemforvalter",
        "IT-systemforvalter",
        "Power BI",
    ]


def test_build_job_search_queries_without_location_preferences():
    from src.job_agent import build_job_search_queries

    profile = {"preferred_roles": ["systemforvalter"]}

    assert build_job_search_queries(
        profile,
        include_locations=False,
    ) == ["systemforvalter"]


def test_build_job_search_queries_combines_role_and_location():
    from src.job_agent import build_job_search_queries

    profile = {
        "preferred_roles": [
            "systemforvalter",
        ],
        "preferred_locations": [
            "Drammen",
        ],
        "excluded_locations": [
            "Østfold",
        ],
        "max_commute_minutes": 60,
    }

    queries = build_job_search_queries(profile)

    assert queries == [
        "systemforvalter Drammen",
    ]


def test_build_job_search_queries_preserves_role_priority():
    from src.job_agent import build_job_search_queries

    profile = {
        "preferred_roles": [
            "systemforvalter",
            "applikasjonsforvalter",
            "power_bi",
        ],
        "preferred_locations": [
            "Drammen",
        ],
        "excluded_locations": [
            "Østfold",
        ],
        "max_commute_minutes": 60,
    }

    queries = build_job_search_queries(profile)

    assert queries == [
        "systemforvalter Drammen",
        "applikasjonsforvalter Drammen",
        "power_bi Drammen",
    ]


def test_build_job_search_queries_preserves_location_priority():
    from src.job_agent import build_job_search_queries

    profile = {
        "preferred_roles": [
            "systemforvalter",
        ],
        "preferred_locations": [
            "Drammen",
            "Asker",
            "Oslo",
        ],
        "excluded_locations": [
            "Østfold",
        ],
        "max_commute_minutes": 60,
    }

    queries = build_job_search_queries(profile)

    assert queries == [
        "systemforvalter Drammen",
        "systemforvalter Asker",
        "systemforvalter Oslo",
    ]


def test_build_job_search_queries_builds_prioritized_search_matrix():
    from src.job_agent import build_job_search_queries

    profile = {
        "preferred_roles": [
            "systemforvalter",
            "applikasjonsforvalter",
        ],
        "preferred_locations": [
            "Drammen",
            "Asker",
            "Oslo",
        ],
        "excluded_locations": [
            "Østfold",
        ],
        "max_commute_minutes": 60,
    }

    queries = build_job_search_queries(profile)

    assert queries == [
        "systemforvalter Drammen",
        "applikasjonsforvalter Drammen",
        "systemforvalter Asker",
        "applikasjonsforvalter Asker",
        "systemforvalter Oslo",
        "applikasjonsforvalter Oslo",
    ]


def test_discover_job_candidates_includes_arbeidsplassen_candidates():
    from src.job_agent import discover_job_candidates

    profile = {
        "preferred_roles": [
            "systemforvalter",
        ],
        "preferred_locations": [
            "Drammen",
        ],
    }

    web_candidate = {
        "query": "systemforvalter Drammen",
        "title": "Applikasjonsforvalter",
        "url": "https://www.finn.no/job/ad/123",
        "content": "Web candidate",
    }

    arbeidsplassen_candidate = {
        "source": "arbeidsplassen",
        "title": "Systemforvalter",
        "url": (
            "https://pam-stilling-feed.nav.no/"
            "api/v1/feedentry/entry-123"
        ),
        "content": "Arbeidsplassen candidate",
    }

    class FakeArbeidsplassenProvider:
        def fetch_feed(
            self,
            *,
            profile=None,
            diagnostics=None,
        ):
            assert profile == {
                "preferred_roles": [
                    "systemforvalter",
                ],
                "preferred_locations": [
                    "Drammen",
                ],
            }

            return [
                arbeidsplassen_candidate
            ]

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path=None,
        diagnostics=None,
    ):
        return [
            web_candidate
        ]

    candidates = discover_job_candidates(
        profile,
        search_service=object(),
        arbeidsplassen_provider=(
            FakeArbeidsplassenProvider()
        ),
        search_jobs_func=fake_search_jobs,
    )

    assert candidates == [
        arbeidsplassen_candidate,
        web_candidate,
    ]


def test_discover_job_candidates_keeps_synthetic_data_engineer():
    from src.job_agent import discover_job_candidates

    profile = {
        "preferred_roles": [
            "data engineer",
            "dataanalyse",
            "Power BI",
        ],
        "preferred_locations": [
            "Oslo",
        ],
    }

    synthetic_candidate = {
        "query": "data engineer Oslo",
        "title": "Synthetic Data Engineer",
        "url": "https://www.finn.no/job/ad/9000000001",
        "content": (
            "Synthetic Employer A søker Synthetic Data Engineer "
            "i Oslo."
        ),
    }

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path=None,
        diagnostics=None,
    ):
        return [synthetic_candidate]

    candidates = discover_job_candidates(
        profile,
        search_service=object(),
        search_jobs_func=fake_search_jobs,
    )

    assert candidates == [
        synthetic_candidate,
    ]


def test_discovery_flow_rejects_url_from_unverified_domain():
    from src.job_agent import discover_job_candidates

    profile = {
        "preferred_roles": ["data engineer"],
        "preferred_locations": ["Oslo"],
        "verified_discovery_domains": ["example-employer.no"],
    }
    verified_url = "https://careers.example-employer.no/jobs/123"
    unknown_url = "https://unknown-jobs.example/jobs/123"

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path=None,
        diagnostics=None,
    ):
        return [
            {"url": verified_url},
            {"url": unknown_url},
        ]

    candidates = discover_job_candidates(
        profile,
        search_service=object(),
        search_jobs_func=fake_search_jobs,
    )

    assert [candidate["url"] for candidate in candidates] == [verified_url]


def test_discovery_flow_keeps_verified_employer_from_search_results():
    from src.job_agent import discover_job_candidates
    from src.web_search import WebSearchResult

    verified_url = "https://careers.example-employer.no/jobs/123"
    unknown_url = "https://unknown-jobs.example/jobs/123"

    class FakeWebSearchService:
        def search(self, query, time_range=None):
            return [
                WebSearchResult(title="Verified", url=verified_url, content=""),
                WebSearchResult(title="Unknown", url=unknown_url, content=""),
            ]

    candidates = discover_job_candidates(
        {
            "preferred_roles": ["data engineer"],
            "preferred_locations": ["Oslo"],
            "verified_discovery_domains": ["example-employer.no"],
        },
        search_service=FakeWebSearchService(),
    )

    assert [candidate["url"] for candidate in candidates] == [verified_url]


def test_discovery_flow_without_verified_domains_keeps_known_sources_only():
    from src.job_agent import discover_job_candidates

    finn_url = "https://www.finn.no/job/ad/123"
    unknown_url = "https://unknown-jobs.example/jobs/123"

    def fake_search_jobs(profile, *, search_service, db_path=None, diagnostics=None):
        return [{"url": finn_url}, {"url": unknown_url}]

    candidates = discover_job_candidates(
        {},
        search_service=object(),
        search_jobs_func=fake_search_jobs,
    )

    assert [candidate["url"] for candidate in candidates] == [finn_url]


def test_discover_job_candidates_collects_same_run_diagnostics():
    from src.job_agent import discover_job_candidates

    profile = {
        "preferred_roles": [
            "systemforvalter",
        ],
        "preferred_locations": [
            "Drammen",
        ],
    }

    feed_candidate = {
        "source": "arbeidsplassen",
        "title": "Systemforvalter",
        "url": "https://pam-stilling-feed.nav.no/api/v1/feedentry/123",
    }

    web_candidate = {
        "source": "web",
        "title": "IT-rådgiver",
        "url": "https://www.finn.no/job/ad/123",
    }

    class FakeArbeidsplassenProvider:
        def fetch_feed(self, *, profile, diagnostics=None):
            return [feed_candidate]

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return [web_candidate]

    diagnostics = {}

    result = discover_job_candidates(
        profile,
        search_service=object(),
        arbeidsplassen_provider=FakeArbeidsplassenProvider(),
        search_jobs_func=fake_search_jobs,
        db_path=None,
        diagnostics=diagnostics,
    )

    assert result == [
        feed_candidate,
        web_candidate,
    ]

    assert diagnostics == {
        "arbeidsplassen": {
            "before_database_filter": 1,
            "database_duplicates": 0,
            "returned": 1,
        },
        "web": {
            "returned": 1,
        },
        "combined": {
            "url_duplicates": 0,
            "accepted": 2,
        },
    }


def test_discovery_diagnostics_include_web_search_filters():
    from src.job_agent import discover_job_candidates

    candidate = {
        "source": "web",
        "title": "Systemforvalter",
        "url": "https://www.finn.no/job/ad/123",
    }

    expected_web_diagnostics = {
        "search_results": 4,
        "source_url_rejected": 1,
        "url_duplicates": 1,
        "database_duplicates": 1,
        "returned": 1,
    }

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        diagnostics.update(
            expected_web_diagnostics
        )
        return [candidate]

    diagnostics = {}

    result = discover_job_candidates(
        {
            "preferred_roles": [
                "systemforvalter",
            ],
            "preferred_locations": [
                "Drammen",
            ],
        },
        search_service=object(),
        arbeidsplassen_provider=None,
        search_jobs_func=fake_search_jobs,
        db_path=None,
        diagnostics=diagnostics,
    )

    assert result == [
        candidate,
    ]

    assert diagnostics["web"] == (
        expected_web_diagnostics
    )

    assert diagnostics["combined"] == {
        "url_duplicates": 0,
        "accepted": 1,
    }


def test_discovery_diagnostics_include_arbeidsplassen_provider_filters():
    from src.job_agent import discover_job_candidates

    candidate = {
        "source": "arbeidsplassen",
        "title": "Systemforvalter",
        "url": "https://pam-stilling-feed.nav.no/api/v1/feedentry/123",
    }

    class FakeArbeidsplassenProvider:
        def fetch_feed(
            self,
            *,
            profile,
            diagnostics=None,
        ):
            diagnostics.update(
                {
                    "items": 4,
                    "active": 3,
                    "inactive": 1,
                    "role_rejected": 1,
                    "location_rejected": 1,
                    "returned": 1,
                }
            )
            return [candidate]

    diagnostics = {}

    result = discover_job_candidates(
        {
            "preferred_roles": ["systemforvalter"],
            "preferred_locations": ["Drammen"],
        },
        search_service=object(),
        arbeidsplassen_provider=FakeArbeidsplassenProvider(),
        search_jobs_func=lambda *args, **kwargs: [],
        db_path=None,
        diagnostics=diagnostics,
    )

    assert result == [candidate]

    assert diagnostics["arbeidsplassen"] == {
        "items": 4,
        "active": 3,
        "inactive": 1,
        "role_rejected": 1,
        "location_rejected": 1,
        "before_database_filter": 1,
        "database_duplicates": 0,
        "returned": 1,
    }


def test_discovery_diagnostics_include_real_feed_and_database_filter(tmp_path):
    import io
    import json
    import sqlite3

    from src.arbeidsplassen_feed import ArbeidsplassenJobProvider
    from src.job_agent import discover_job_candidates

    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "CREATE TABLE Jobs (Position TEXT, CompanyName TEXT, JobURL TEXT)"
        )
        connection.execute(
            "INSERT INTO Jobs VALUES (?, ?, ?)",
            ("Systemforvalter", "Example AS", "https://example.test/existing"),
        )

    def item(identifier, status, title, municipal):
        return {
            "title": title,
            "url": f"/{identifier}",
            "content_text": "Stilling",
            "_feed_entry": {
                "uuid": identifier,
                "status": status,
                "title": title,
                "municipal": municipal,
            },
        }

    payload = {
        "items": [
            item("existing", "ACTIVE", "Systemforvalter", "Drammen"),
            item("new", "ACTIVE", "Systemforvalter", "Drammen"),
            item("role", "ACTIVE", "Sykepleier", "Drammen"),
            item("location", "ACTIVE", "Systemforvalter", "Fredrikstad, Østfold"),
            item("inactive", "INACTIVE", "Systemforvalter", "Drammen"),
        ]
    }
    observed_urls = []

    def fake_opener(request, timeout=None):
        observed_urls.append(request.full_url)
        return io.BytesIO(json.dumps(payload).encode("utf-8"))

    provider = ArbeidsplassenJobProvider(
        base_url="https://example.test",
        opener=fake_opener,
    )
    diagnostics = {}
    candidates = discover_job_candidates(
        {
            "preferred_roles": ["systemforvalter"],
            "preferred_locations": ["Drammen"],
            "verified_discovery_domains": ["example.test"],
        },
        search_service=object(),
        arbeidsplassen_provider=provider,
        search_jobs_func=lambda *args, **kwargs: [],
        db_path=db_path,
        diagnostics=diagnostics,
    )

    assert observed_urls == ["https://example.test/api/v1/feed?last=true"]
    assert [candidate["source_id"] for candidate in candidates] == ["new"]
    assert diagnostics["arbeidsplassen"] == {
        "items": 5,
        "active": 4,
        "inactive": 1,
        "role_rejected": 1,
        "role_rejected_titles": ["Sykepleier"],
        "location_rejected": 1,
        "before_database_filter": 2,
        "database_duplicates": 1,
        "returned": 1,
    }


def test_discovery_diagnostics_count_duplicate_urls_and_keep_missing_urls():
    from src.job_agent import discover_job_candidates

    feed = [{"url": "https://www.finn.no/job/ad/123"}, {"title": "Feed without URL"}]
    web = [
        {"url": "https://www.finn.no/job/ad/123"},
        {"url": "https://www.finn.no/job/ad/123"},
        {"title": "Web without URL"},
    ]

    class FakeProvider:
        def fetch_feed(self, *, profile, diagnostics=None):
            return feed

    def fake_search(profile, *, search_service, db_path, diagnostics=None):
        return web

    diagnostics = {}
    result = discover_job_candidates(
        {},
        search_service=object(),
        arbeidsplassen_provider=FakeProvider(),
        search_jobs_func=fake_search,
        diagnostics=diagnostics,
    )

    assert result == [feed[0], feed[1], web[2]]
    assert diagnostics == {
        "arbeidsplassen": {
            "before_database_filter": 2,
            "database_duplicates": 0,
            "returned": 2,
        },
        "web": {"returned": 3},
        "combined": {"url_duplicates": 2, "accepted": 3},
    }


def test_discovery_diagnostics_counts_arbeidsplassen_database_duplicates(
    tmp_path,
):
    import sqlite3

    from src.job_agent import discover_job_candidates

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE Jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                JobURL TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO Jobs (
                Position,
                CompanyName,
                JobURL
            )
            VALUES (?, ?, ?)
            """,
            (
                "Systemforvalter",
                "Existing AS",
                "existing-url",
            ),
        )

    feed_candidates = [
        {
            "source": "arbeidsplassen",
            "title": "Systemforvalter",
            "url": "existing-url",
        },
        {
            "source": "arbeidsplassen",
            "title": "IT-rådgiver",
            "url": "https://pam-stilling-feed.nav.no/api/v1/feedentry/new",
        },
    ]

    class FakeArbeidsplassenProvider:
        def fetch_feed(self, *, profile, diagnostics=None):
            return feed_candidates

    diagnostics = {}

    result = discover_job_candidates(
        {
            "preferred_roles": ["systemforvalter"],
            "preferred_locations": ["Drammen"],
        },
        search_service=object(),
        arbeidsplassen_provider=FakeArbeidsplassenProvider(),
        search_jobs_func=lambda *args, **kwargs: [],
        db_path=db_path,
        diagnostics=diagnostics,
    )

    assert result == [
        feed_candidates[1],
    ]

    assert diagnostics["arbeidsplassen"] == {
        "before_database_filter": 2,
        "database_duplicates": 1,
        "returned": 1,
    }


def test_discover_job_candidates_excludes_existing_arbeidsplassen_job(
    tmp_path,
):
    import sqlite3

    from src.job_agent import discover_job_candidates

    db_path = tmp_path / "jobs.db"

    existing_url = (
        "https://arbeidsplassen.nav.no/"
        "stillinger/stilling/job-123"
    )

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                JobURL TEXT
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                Position,
                CompanyName,
                JobURL
            )
            VALUES (?, ?, ?)
            """,
            (
                "Systemforvalter",
                "Example AS",
                existing_url,
            ),
        )

    arbeidsplassen_candidate = {
        "title": "Systemforvalter",
        "url": existing_url,
        "content": "Arbeidsplassen candidate",
    }

    class FakeArbeidsplassenProvider:
        def fetch_feed(
            self,
            *,
            profile=None,
            diagnostics=None,
        ):
            return [
                arbeidsplassen_candidate
            ]

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path=None,
        diagnostics=None,
    ):
        return []

    profile = {
        "preferred_roles": [
            "systemforvalter",
        ],
        "preferred_locations": [
            "Drammen",
        ],
    }

    diagnostics = {}
    candidates = discover_job_candidates(
        profile,
        search_service=object(),
        arbeidsplassen_provider=(
            FakeArbeidsplassenProvider()
        ),
        search_jobs_func=fake_search_jobs,
        db_path=db_path,
        diagnostics=diagnostics,
    )

    assert candidates == []
    assert diagnostics["arbeidsplassen"] == {
        "before_database_filter": 1,
        "database_duplicates": 1,
        "returned": 0,
    }


def test_search_jobs_runs_profile_query_through_search_service():
    from src.job_agent import search_jobs
    from src.web_search import WebSearchResult

    class FakeWebSearchService:
        def __init__(self):
            self.queries = []

        def search(
            self,
            query: str,
            time_range=None,
        ):
            self.queries.append(query)

            return [
                WebSearchResult(
                    title="Systemforvalter",
                    url=(
                        "https://arbeidsplassen.nav.no/"
                        "stillinger/stilling/123"
                    ),
                    content="Systemforvaltning og Microsoft 365",
                )
            ]

    profile = {
        "preferred_roles": [
            "systemforvalter",
        ],
        "preferred_locations": [
            "Drammen",
        ],
        "excluded_locations": [
            "Østfold",
        ],
        "max_commute_minutes": 60,
    }

    search_service = FakeWebSearchService()

    results = search_jobs(
        profile,
        search_service=search_service,
    )

    assert search_service.queries == [
        "!duckduckgo site:finn.no/job systemforvalter Drammen",
        "systemforvalter Drammen",
    ]

    assert results == [
        {
            "query": "systemforvalter Drammen",
            "title": "Systemforvalter",
            "url": (
                "https://arbeidsplassen.nav.no/"
                "stillinger/stilling/123"
            ),
            "content": "Systemforvaltning og Microsoft 365",
        }
    ]


def test_search_jobs_prioritizes_finn_before_general_search():
    from src.job_agent import search_jobs

    class FakeWebSearchService:
        def __init__(self):
            self.queries = []

        def search(self, query, time_range=None):
            self.queries.append(query)
            return []

    service = FakeWebSearchService()
    profile = {
        "preferred_roles": ["systemforvalter"],
        "preferred_locations": ["Drammen"],
    }

    search_jobs(
        profile,
        search_service=service,
    )

    assert service.queries[0] == (
        "!duckduckgo site:finn.no/job systemforvalter Drammen"
    )


@pytest.mark.parametrize("failed_source", [None, "finn", "general"])
def test_search_jobs_preserves_finn_and_general_results(failed_source):
    from types import SimpleNamespace

    from src.job_agent import search_jobs

    finn_url = "https://www.finn.no/job/ad/123"
    general_url = "https://arbeidsplassen.nav.no/stillinger/stilling/456"

    class FakeWebSearchService:
        def __init__(self):
            self.queries = []

        def search(self, query):
            self.queries.append(query)
            source = "finn" if query.startswith("!duckduckgo site:") else "general"
            if source == failed_source:
                raise RuntimeError(f"{source} unavailable")
            return [
                SimpleNamespace(
                    title="Systemforvalter",
                    url=finn_url if source == "finn" else general_url,
                    content="",
                )
            ]

    service = FakeWebSearchService()
    results = search_jobs(
        {
            "preferred_roles": ["systemforvalter"],
            "preferred_locations": ["Drammen"],
        },
        search_service=service,
    )

    assert service.queries == [
        "!duckduckgo site:finn.no/job systemforvalter Drammen",
        "systemforvalter Drammen",
    ]
    assert {result["url"] for result in results} == (
        ({finn_url} if failed_source != "finn" else set())
        | ({general_url} if failed_source != "general" else set())
    )


def test_search_jobs_keeps_synthetic_data_engineer():
    from src.job_agent import search_jobs
    from src.web_search import WebSearchResult

    first_url = "https://www.finn.no/job/ad/9000000001"

    class FakeWebSearchService:
        def __init__(self):
            self.queries = []

        def search(
            self,
            query: str,
            time_range=None,
        ):
            self.queries.append(query)

            if query == "data engineer Oslo":
                return [
                    WebSearchResult(
                        title="Synthetic Data Engineer",
                        url=first_url,
                        content=(
                            "Synthetic Employer A søker Data Engineer "
                            "i Oslo."
                        ),
                    )
                ]

            return []

    profile = {
        "preferred_roles": [
            "data engineer",
        ],
        "preferred_locations": [
            "Oslo",
        ],
    }

    search_service = FakeWebSearchService()

    results = search_jobs(
        profile,
        search_service=search_service,
    )

    assert results == [
        {
            "query": "data engineer Oslo",
            "title": "Synthetic Data Engineer",
            "url": first_url,
            "content": (
                "Synthetic Employer A søker Data Engineer "
                "i Oslo."
            ),
        }
    ]


def test_search_jobs_deduplicates_result_pages_across_searches():
    from types import SimpleNamespace

    from src.job_agent import search_jobs

    page_url = "https://www.finn.no/job/search?q=systemforvalter"

    class FakeWebSearchService:
        def search(self, query):
            return [
                SimpleNamespace(
                    title="Ledige stillinger",
                    url=page_url,
                    content="",
                )
            ]

    requests = []
    search_jobs(
        {
            "preferred_roles": ["systemforvalter"],
            "preferred_locations": ["Drammen"],
        },
        search_service=FakeWebSearchService(),
        result_page_requests=requests,
    )

    assert requests == [
        {
            "query": "systemforvalter Drammen",
            "page_url": page_url,
            "max_candidates": 10,
        }
    ]


def test_search_jobs_expands_finn_result_page_when_no_direct_ads():
    from src.job_agent import search_jobs
    from src.web_search import WebSearchResult

    result_page_url = (
        "https://www.finn.no/job/"
        "search?q=data+engineer"
    )

    first_url = (
        "https://www.finn.no/job/ad/9000000001"
    )

    standard_url = (
        "https://www.finn.no/job/ad/9000000002"
    )

    class FakeWebSearchService:
        def search(
            self,
            query: str,
            time_range=None,
        ):
            if query == "data engineer Oslo":
                return [
                    WebSearchResult(
                        title=(
                            "Ledige stillinger - "
                            "data engineer i Oslo"
                        ),
                        url=result_page_url,
                        content=(
                            "Ledige Data Engineer-"
                            "stillinger i Oslo."
                        ),
                    )
                ]

            return []

    discovery_calls = []

    def fake_result_page_discovery(
        *,
        query,
        page_url,
        max_candidates=10,
    ):
        discovery_calls.append(
            {
                "query": query,
                "page_url": page_url,
                "max_candidates": max_candidates,
            }
        )

        return [
            {
                "source": "finn_result_page",
                "query": query,
                "url": first_url,
            },
            {
                "source": "finn_result_page",
                "query": query,
                "url": standard_url,
            },
        ]

    profile = {
        "preferred_roles": [
            "data engineer",
        ],
        "preferred_locations": [
            "Oslo",
        ],
    }

    result = search_jobs(
        profile,
        search_service=FakeWebSearchService(),
        result_page_discovery_func=(
            fake_result_page_discovery
        ),
    )

    assert discovery_calls == [
        {
            "query": "data engineer Oslo",
            "page_url": result_page_url,
            "max_candidates": 10,
        }
    ]

    assert [
        item["url"]
        for item in result
    ] == [
        first_url,
        standard_url,
    ]


def test_search_jobs_collects_finn_result_page_request():
    from src.job_agent import search_jobs
    from src.web_search import WebSearchResult

    result_page_url = (
        "https://www.finn.no/job/"
        "search?q=data+engineer"
    )

    class FakeWebSearchService:
        def search(
            self,
            query: str,
            time_range=None,
        ):
            if query == "data engineer Oslo":
                return [
                    WebSearchResult(
                        title=(
                            "Ledige stillinger - "
                            "data engineer i Oslo"
                        ),
                        url=result_page_url,
                        content="FINN Jobb",
                    ),
                ]

            return []

    requests = []

    result = search_jobs(
        {
            "preferred_roles": ["data engineer"],
            "preferred_locations": ["Oslo"],
        },
        search_service=FakeWebSearchService(),
        result_page_requests=requests,
    )

    assert result == []

    assert requests == [
        {
            "query": "data engineer Oslo",
            "page_url": result_page_url,
            "max_candidates": 10,
        }
    ]


def test_search_jobs_skips_finn_result_page_when_direct_ad_exists():
    from src.job_agent import search_jobs
    from src.web_search import WebSearchResult

    result_page_url = (
        "https://www.finn.no/job/"
        "search?q=data+engineer"
    )
    direct_url = (
        "https://www.finn.no/job/ad/9000000003"
    )

    class FakeWebSearchService:
        def search(
            self,
            query: str,
            time_range=None,
        ):
            if query == "data engineer Oslo":
                return [
                    WebSearchResult(
                        title="Data Engineer | FINN.no",
                        url=direct_url,
                        content="Data Engineer i Oslo",
                    ),
                    WebSearchResult(
                        title=(
                            "Ledige stillinger - "
                            "data engineer i Oslo"
                        ),
                        url=result_page_url,
                        content=(
                            "Ledige Data Engineer-"
                            "stillinger i Oslo."
                        ),
                    ),
                ]

            return []

    def fail_if_result_page_is_expanded(
        **kwargs,
    ):
        raise AssertionError(
            "FINN result page should not be expanded "
            "when a direct job ad already exists."
        )

    profile = {
        "preferred_roles": [
            "data engineer",
        ],
        "preferred_locations": [
            "Oslo",
        ],
    }

    result = search_jobs(
        profile,
        search_service=FakeWebSearchService(),
        result_page_discovery_func=(
            fail_if_result_page_is_expanded
        ),
    )

    assert [
        item["url"]
        for item in result
    ] == [
        direct_url,
    ]


def test_search_jobs_filters_database_duplicates_from_finn_result_page(
    tmp_path,
):
    import sqlite3

    from src.job_agent import search_jobs
    from src.web_search import WebSearchResult

    db_path = tmp_path / "jobs.db"

    first_url = "https://www.finn.no/job/ad/9000000001"
    standard_url = "https://www.finn.no/job/ad/9000000002"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                JobURL TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                JobURL
            )
            VALUES (?, ?, ?, ?)
            """,
            (
                99,
                "Synthetic Data Engineer",
                "Synthetic Employer A",
                first_url,
            ),
        )

    class FakeWebSearchService:
        def search(
            self,
            query: str,
            time_range=None,
        ):
            return [
                WebSearchResult(
                    title="Data Engineer i Oslo",
                    url=(
                        "https://www.finn.no/job/"
                        "search?q=data+engineer"
                    ),
                    content="FINN Jobb",
                ),
            ]

    def fake_result_page_discovery(
        *,
        query,
        page_url,
        max_candidates=10,
    ):
        return [
            {
                "source": "finn_result_page",
                "query": query,
                "url": first_url,
            },
            {
                "source": "finn_result_page",
                "query": query,
                "url": standard_url,
            },
        ]

    profile = {
        "preferred_roles": ["data engineer"],
        "preferred_locations": ["Oslo"],
    }

    results = search_jobs(
        profile,
        search_service=FakeWebSearchService(),
        db_path=db_path,
        result_page_discovery_func=fake_result_page_discovery,
    )

    assert [
        item["url"]
        for item in results
    ] == [
        standard_url,
    ]


def test_search_jobs_continues_when_finn_result_page_discovery_fails():
    from src.job_agent import search_jobs
    from src.web_search import WebSearchResult

    direct_url = (
        "https://www.finn.no/job/ad/9000000003"
    )

    class FakeWebSearchService:
        def search(
            self,
            query: str,
            time_range=None,
        ):
            if query == "data engineer Oslo":
                return [
                    WebSearchResult(
                        title="Data Engineer i Oslo",
                        url=(
                            "https://www.finn.no/job/"
                            "search?q=data+engineer"
                        ),
                        content="FINN Jobb",
                    ),
                ]

            if query == "systemforvalter Oslo":
                return [
                    WebSearchResult(
                        title="Systemforvalter",
                        url=direct_url,
                        content="Systemforvalter i Oslo",
                    ),
                ]

            return []

    def failing_result_page_discovery(
        **kwargs,
    ):
        raise RuntimeError(
            "FINN result page unavailable"
        )

    profile = {
        "preferred_roles": [
            "data engineer",
            "systemforvalter",
        ],
        "preferred_locations": [
            "Oslo",
        ],
    }

    results = search_jobs(
        profile,
        search_service=FakeWebSearchService(),
        result_page_discovery_func=(
            failing_result_page_discovery
        ),
    )

    assert [
        item["url"]
        for item in results
    ] == [
        direct_url,
    ]


def test_search_jobs_runs_multiple_queries_in_priority_order():
    from src.job_agent import search_jobs

    class FakeWebSearchService:
        def __init__(self):
            self.queries = []

        def search(
            self,
            query: str,
            time_range=None,
        ):
            self.queries.append(query)
            return []

    profile = {
        "preferred_roles": [
            "systemforvalter",
            "applikasjonsforvalter",
        ],
        "preferred_locations": [
            "Drammen",
            "Asker",
        ],
        "excluded_locations": [
            "Østfold",
        ],
        "max_commute_minutes": 60,
    }

    search_service = FakeWebSearchService()

    results = search_jobs(
        profile,
        search_service=search_service,
    )

    assert search_service.queries == [
        "!duckduckgo site:finn.no/job systemforvalter Drammen",
        "!google site:finn.no/job systemforvalter Drammen",
        "systemforvalter Drammen",
        "jobb stilling systemforvalter Drammen",
        "!duckduckgo site:finn.no/job applikasjonsforvalter Drammen",
        "!google site:finn.no/job applikasjonsforvalter Drammen",
        "applikasjonsforvalter Drammen",
        "jobb stilling applikasjonsforvalter Drammen",
        "!duckduckgo site:finn.no/job systemforvalter Asker",
        "!google site:finn.no/job systemforvalter Asker",
        "systemforvalter Asker",
        "jobb stilling systemforvalter Asker",
        "!duckduckgo site:finn.no/job applikasjonsforvalter Asker",
        "!google site:finn.no/job applikasjonsforvalter Asker",
        "applikasjonsforvalter Asker",
        "jobb stilling applikasjonsforvalter Asker",
    ]

    assert results == []


def test_search_jobs_continues_when_one_query_returns_no_results():
    from types import SimpleNamespace

    from src.job_agent import search_jobs

    class FakeSearchService:
        def search(self, query):
            if query == "systemforvalter Drammen":
                return []

            if query == "systemforvalter Oslo":
                return [
                    SimpleNamespace(
                        title="Systemforvalter",
                        url="https://www.finn.no/job/ad/123456789",
                        content="Relevant jobb",
                    )
                ]

            return []

    profile = {
        "preferred_roles": ["systemforvalter"],
        "preferred_locations": ["Drammen", "Oslo"],
    }

    results = search_jobs(
        profile,
        search_service=FakeSearchService(),
    )

    assert len(results) == 1
    assert results[0]["url"] == (
        "https://www.finn.no/job/ad/123456789"
    )
    assert results[0]["query"] == "systemforvalter Oslo"


def test_search_jobs_retries_empty_query_with_job_context():
    from types import SimpleNamespace

    from src.job_agent import search_jobs

    class FakeSearchService:
        def __init__(self):
            self.queries = []

        def search(self, query):
            self.queries.append(query)

            if query == "systemforvalter Drammen":
                return []

            if query == "jobb stilling systemforvalter Drammen":
                return [
                    SimpleNamespace(
                        title="Systemforvalter",
                        url=(
                            "https://arbeidsplassen.nav.no/"
                            "stillinger/stilling/123"
                        ),
                        content="Relevant stillingsannonse",
                    )
                ]

            return []

    profile = {
        "preferred_roles": [
            "systemforvalter",
        ],
        "preferred_locations": [
            "Drammen",
        ],
    }

    search_service = FakeSearchService()
    diagnostics = {}

    results = search_jobs(
        profile,
        search_service=search_service,
        diagnostics=diagnostics,
    )

    assert search_service.queries == [
        "!duckduckgo site:finn.no/job systemforvalter Drammen",
        "!google site:finn.no/job systemforvalter Drammen",
        "systemforvalter Drammen",
        "jobb stilling systemforvalter Drammen",
    ]

    assert results == [
        {
            "query": "systemforvalter Drammen",
            "title": "Systemforvalter",
            "url": (
                "https://arbeidsplassen.nav.no/"
                "stillinger/stilling/123"
            ),
            "content": "Relevant stillingsannonse",
        }
    ]
    assert diagnostics == {
        "search_results": 1,
        "source_url_rejected": 0,
        "source_url_rejected_samples": [],
        "url_duplicates": 0,
        "database_duplicates": 0,
        "returned": 1,
    }


def test_search_jobs_deduplicates_same_job_across_queries():
    from types import SimpleNamespace

    from src.job_agent import search_jobs

    class FakeSearchService:
        def search(self, query):
            return [
                SimpleNamespace(
                    title="Digital rådgiver",
                    url="https://www.finn.no/job/ad/987654321",
                    content="Relevant jobb",
                )
            ]

    profile = {
        "preferred_roles": [
            "digitaliseringsrådgiver",
            "IT-rådgiver",
        ],
        "preferred_locations": ["Drammen"],
    }

    results = search_jobs(
        profile,
        search_service=FakeSearchService(),
    )

    assert len(results) == 1
    assert results[0]["url"] == (
        "https://www.finn.no/job/ad/987654321"
    )


def test_search_jobs_continues_when_one_search_query_fails():
    from types import SimpleNamespace

    from src.job_agent import search_jobs

    class FakeSearchService:
        def search(self, query):
            if query == "systemforvalter Drammen":
                raise RuntimeError("temporary search failure")

            if query == "systemforvalter Oslo":
                return [
                    SimpleNamespace(
                        title="Systemforvalter",
                        url="https://www.finn.no/job/ad/246813579",
                        content="Relevant jobb",
                    )
                ]

            return []

    profile = {
        "preferred_roles": ["systemforvalter"],
        "preferred_locations": ["Drammen", "Oslo"],
    }

    results = search_jobs(
        profile,
        search_service=FakeSearchService(),
    )

    assert len(results) == 1
    assert results[0]["url"] == (
        "https://www.finn.no/job/ad/246813579"
    )
    assert results[0]["query"] == "systemforvalter Oslo"


def test_search_jobs_deduplicates_results_by_url():
    from src.job_agent import search_jobs
    from src.web_search import WebSearchResult

    class FakeWebSearchService:
        def search(
            self,
            query: str,
            time_range=None,
        ):
            return [
                WebSearchResult(
                    title="Systemforvalter",
                    url=(
                        "https://arbeidsplassen.nav.no/"
                        "stillinger/stilling/123"
                    ),
                    content="Microsoft 365 og Azure",
                )
            ]

    profile = {
        "preferred_roles": [
            "systemforvalter",
        ],
        "preferred_locations": [
            "Drammen",
            "Oslo",
        ],
        "excluded_locations": [
            "Østfold",
        ],
        "max_commute_minutes": 60,
    }

    results = search_jobs(
        profile,
        search_service=FakeWebSearchService(),
    )

    assert results == [
        {
            "query": "systemforvalter Drammen",
            "title": "Systemforvalter",
            "url": (
                "https://arbeidsplassen.nav.no/"
                "stillinger/stilling/123"
            ),
            "content": "Microsoft 365 og Azure",
        }
    ]


def test_search_jobs_collects_filter_diagnostics(
    tmp_path,
):
    import sqlite3

    from src.job_agent import search_jobs

    db_path = tmp_path / "jobs.db"

    scheme = "https" + "://"
    valid_url = scheme + "www.finn.no/job/ad/123"
    existing_url = scheme + "www.finn.no/job/ad/456"
    rejected_url = scheme + "example.com/search"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE Jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                JobURL TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO Jobs (
                Position,
                CompanyName,
                JobURL
            )
            VALUES (?, ?, ?)
            """,
            (
                "Existing job",
                "Example AS",
                existing_url,
            ),
        )

    class SearchResult:
        def __init__(
            self,
            title,
            url,
            content="",
        ):
            self.title = title
            self.url = url
            self.content = content

    valid_result = SearchResult(
        "Systemforvalter",
        valid_url,
    )

    duplicate_result = SearchResult(
        "Systemforvalter duplicate",
        valid_url,
    )

    existing_result = SearchResult(
        "Existing job",
        existing_url,
    )

    rejected_result = SearchResult(
        "Search page",
        rejected_url,
    )

    class FakeSearchService:
        def search(self, query):
            return [
                valid_result,
                duplicate_result,
                existing_result,
                rejected_result,
            ]

    profile = {
        "preferred_roles": [
            "systemforvalter",
        ],
        "preferred_locations": [
            "Drammen",
        ],
    }

    diagnostics = {}

    result = search_jobs(
        profile,
        search_service=FakeSearchService(),
        db_path=db_path,
        diagnostics=diagnostics,
    )

    assert result == [
        {
            "query": "systemforvalter Drammen",
            "title": "Systemforvalter",
            "url": valid_url,
            "content": "",
        }
    ]

    assert diagnostics == {
        "search_results": 8,
        "source_url_rejected": 2,
        "source_url_rejected_samples": [
            {"title": "Search page", "url": rejected_url},
            {"title": "Search page", "url": rejected_url},
        ],
        "url_duplicates": 4,
        "database_duplicates": 1,
        "returned": 1,
    }


def test_search_jobs_diagnostics_include_limited_rejected_source_samples():
    from src.job_agent import search_jobs

    scheme = "https" + "://"

    class SearchResult:
        def __init__(self, title, url):
            self.title = title
            self.url = url
            self.content = ""

    rejected_results = [
        SearchResult(
            f"Rejected result {index}",
            scheme + f"example.com/result/{index}",
        )
        for index in range(12)
    ]

    class FakeSearchService:
        def search(self, query):
            return rejected_results

    diagnostics = {}

    result = search_jobs(
        {
            "preferred_roles": [
                "systemforvalter",
            ],
            "preferred_locations": [
                "Drammen",
            ],
        },
        search_service=FakeSearchService(),
        diagnostics=diagnostics,
    )

    assert result == []

    assert diagnostics["search_results"] == 24
    assert diagnostics["source_url_rejected"] == 24

    assert diagnostics["source_url_rejected_samples"] == [
        {
            "title": f"Rejected result {index}",
            "url": scheme + f"example.com/result/{index}",
        }
        for index in range(10)
    ]


def test_search_jobs_filters_urls_already_in_database(
    tmp_path,
):
    import sqlite3

    from src.job_agent import search_jobs
    from src.web_search import WebSearchResult

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.execute(
        """
        INSERT INTO Jobs (
            Position,
            CompanyName,
            JobURL
        )
        VALUES (?, ?, ?)
        """,
        (
            "Systemforvalter",
            "Eksisterende AS",
            "https://www.finn.no/job/ad/482060093",
        ),
    )
    db.commit()
    db.close()

    class FakeWebSearchService:
        def search(
            self,
            query: str,
            time_range=None,
        ):
            return [
                WebSearchResult(
                    title="Systemforvalter",
                    url="https://www.finn.no/job/ad/482060093",
                    content="Eksisterende stilling",
                ),
                WebSearchResult(
                    title="Applikasjonsforvalter",
                    url=(
                        "https://arbeidsplassen.nav.no/"
                        "stillinger/stilling/456"
                    ),
                    content="Ny stilling",
                ),
            ]

    profile = {
        "preferred_roles": [
            "systemforvalter",
        ],
        "preferred_locations": [
            "Drammen",
        ],
        "excluded_locations": [
            "Østfold",
        ],
        "max_commute_minutes": 60,
    }

    results = search_jobs(
        profile,
        search_service=FakeWebSearchService(),
        db_path=db_path,
    )

    assert results == [
        {
            "query": "systemforvalter Drammen",
            "title": "Applikasjonsforvalter",
            "url": (
                "https://arbeidsplassen.nav.no/"
                "stillinger/stilling/456"
            ),
            "content": "Ny stilling",
        }
    ]


@pytest.mark.anyio
async def test_read_job_page_reads_candidate_url():
    from src.job_agent import read_job_page
    from src.services.ego_browser import EgoBrowserReadResult

    class FakePageReader:
        def __init__(self):
            self.urls = []

        async def read_page(
            self,
            url: str,
            **kwargs,
        ):
            self.urls.append(url)

            return EgoBrowserReadResult(
                task_space_id=1,
                page="job-page",
                title="Junior IT System Engineer",
                url=url,
                snapshot=(
                    "Stilling: Junior IT System Engineer\n"
                    "Arbeidsgiver: Eksempel AS\n"
                    "Sted: Oslo\n"
                    "Kvalifikasjoner:\n"
                    "- Erfaring med Microsoft 365"
                ),
            )

    candidate = {
        "title": "Junior IT System Engineer",
        "url": "https://example.com/jobs/123",
        "content": "Microsoft 365 og Azure",
    }

    page_reader = FakePageReader()

    result = await read_job_page(
        candidate,
        page_reader=page_reader,
    )

    assert page_reader.urls == [
        "https://example.com/jobs/123",
    ]

    assert result == {
        "title": "Junior IT System Engineer",
        "url": "https://example.com/jobs/123",
        "snapshot": (
            "Stilling: Junior IT System Engineer\n"
            "Arbeidsgiver: Eksempel AS\n"
            "Sted: Oslo\n"
            "Kvalifikasjoner:\n"
            "- Erfaring med Microsoft 365"
        ),
    }


@pytest.mark.anyio
async def test_verify_action_queue_job_rejects_inactive_simi_ad():
    from src.job_agent import structure_job_page, verify_action_queue_job
    from src.services.ego_browser import EgoBrowserReadResult

    snapshot = (
        "<!DOCTYPE html>"
        '<html lang="nb">'
        "<head>"
        "<title>"
        "IT-konsulent / IT-support | FINN.no"
        "</title>"
        '<meta content="479059307" name="adid">'
        "</head>"
        "<body>"
        r'\"adId\",\"479059307\",'
        r'\"adStatus\",\"INACTIVE\",'
        r'\"datePosted\",\"2026-10-18\",'
        r'\"organization\"'
        "</body>"
        "</html>"
    )

    job_ad = structure_job_page({
        "title": "FINN",
        "url": "https://www.finn.no/job/ad/479059307",
        "snapshot": snapshot,
    })
    assert job_ad["position"] == "IT-konsulent / IT-support"

    class FakePageReader:
        def __init__(self):
            self.urls = []

        async def read_page(
            self,
            url: str,
            **kwargs,
        ):
            self.urls.append(url)

            return EgoBrowserReadResult(
                task_space_id=1,
                page="job-page",
                url=url,
                title="FINN",
                snapshot=snapshot,
            )

    job = {
        "JobID": 3,
        "Position": "IT-konsulent / IT-support",
        "CompanyName": "SiMi Consulting AS",
        "Deadline": None,
        "JobURL": "https://www.finn.no/job/ad/479059307",
        "Applied": 0,
        "Status": "Vurderes",
        "Notes": "Søknadsfrist snarest.",
        "Priority": "Vurder denne uken",
    }

    page_reader = FakePageReader()

    result = await verify_action_queue_job(
        job,
        page_reader,
    )

    assert page_reader.urls == [
        "https://www.finn.no/job/ad/479059307"
    ]

    assert result == {
        "verified": False,
        "active": False,
    }


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("snapshot", "expected"),
    [
        ("Stilling: Systemforvalter\nArbeidsgiver: Example AS", True),
        ('Stilling: Systemforvalter\n"adStatus","INACTIVE"', False),
        ('Stilling: Systemforvalter\n"adStatus": "INACTIVE"', False),
        ('Stilling: Systemforvalter\n"adStatus":"INACTIVE"', False),
        ('Stilling: Systemforvalter\n"adStatus":"ACTIVE"', True),
        ('Stilling: Systemforvalter\n' + r'\"adStatus\",\"ACTIVE\"', True),
        ("ANNONSEN ER IKKE LENGER AKTIV", False),
        ("Stillingen kan være besatt eller utløpt.", False),
        ("Ugyldig side uten stillingsinformasjon", False),
        ("", False),
    ],
)
async def test_verify_action_queue_job_checks_page(snapshot, expected):
    from src.job_agent import verify_action_queue_job
    from src.services.ego_browser import EgoBrowserReadResult

    class FakePageReader:
        async def read_page(self, url):
            return EgoBrowserReadResult(
                task_space_id=1,
                page="job-page",
                title="Stillingsannonse",
                url=url,
                snapshot=snapshot,
            )

    result = await verify_action_queue_job(
        {"Position": "Systemforvalter", "JobURL": "https://example.com/job"},
        FakePageReader(),
    )

    assert result == {"verified": expected, "active": expected}


@pytest.mark.anyio
async def test_verify_action_queue_job_without_url_does_not_read_page():
    from src.job_agent import verify_action_queue_job

    result = await verify_action_queue_job(
        {"Position": "Systemforvalter"},
        page_reader=None,
    )

    assert result == {"verified": False, "active": False}


def test_structure_job_page_creates_job_ad_and_preserves_url():
    from src.job_agent import structure_job_page

    page = {
        "title": "Junior IT System Engineer",
        "url": "https://example.com/jobs/123",
        "snapshot": (
            "Stilling: Junior IT System Engineer\n"
            "Arbeidsgiver: Eksempel AS\n"
            "Sted: Oslo\n"
            "Kvalifikasjoner:\n"
            "- Minimum 2 års erfaring med Microsoft 365"
        ),
    }

    job_ad = structure_job_page(page)

    assert job_ad["position"] == "Junior IT System Engineer"
    assert job_ad["company"] == "Eksempel AS"
    assert job_ad["location"] == "Oslo"
    assert job_ad["url"] == "https://example.com/jobs/123"
    assert job_ad["requirements"] == [
        {
            "skill": "Microsoft 365",
            "minimum_years": 2,
            "required": True,
        }
    ]


def test_structure_job_page_rejects_invalid_page_content():
    import pytest

    from src.job_agent import structure_job_page

    page = {
        "title": "FINN",
        "url": "https://www.finn.no/job/ad/482308159",
        "snapshot": (
            '{"browser-warning":{"broadcast":{"content":{"hello":'
            '"Hei! Vi ser at du bruker en eldre nettleser"}}},'
            '"onboarding.dialog":{"content":{"first-screen":{}}}}'
        ),
    }

    with pytest.raises(
        ValueError,
        match="does not contain verifiable job advertisement content",
    ):
        structure_job_page(page)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("qualification", "evidence", "experience_unknown"),
    [
        ("Kjennskap til Power BI", "Data og BI: Power BI", False),
        ("Erfaring med Power BI", "Data og BI: Power BI", True),
        ("Erfaring med Power BI", "Arbeidserfaring med Power BI", True),
    ],
    ids=["competence-only", "undocumented-experience", "documented-experience"],
)
async def test_evaluate_job_candidate_reads_structures_and_evaluates(
    tmp_path, qualification, evidence, experience_unknown,
):
    import sqlite3

    from src.job_agent import evaluate_job_candidate
    from src.services.candidate_profile import build_candidate_profile
    from src.services.ego_browser import EgoBrowserReadResult

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    class FakePageReader:
        async def read_page(
            self,
            url: str,
            **kwargs,
        ):
            return EgoBrowserReadResult(
                task_space_id=1,
                page="job-page",
                title="BI-konsulent",
                url=url,
                snapshot=(
                    "Stilling: BI-konsulent\n"
                    "Arbeidsgiver: Eksempel AS\n"
                    "Sted: Drammen\n"
                    "Kvalifikasjoner:\n"
                    f"- {qualification}"
                ),
            )

    candidate = {
        "query": "power_bi Drammen",
        "title": "BI-konsulent",
        "url": "https://example.com/jobs/bi-123",
        "content": "Power BI og analyse",
    }

    candidate_profile = build_candidate_profile(evidence, ["Power BI"])

    result = await evaluate_job_candidate(
        candidate,
        page_reader=FakePageReader(),
        db_path=db_path,
        candidate_profile=candidate_profile,
    )

    assert result["duplicate"] is False
    assert result["continue_evaluation"] is True
    assert result["requirements_match"] == (None if experience_unknown else 15)
    assert result["professional_match"] == (None if experience_unknown else 30)

    expected_matches = [
        {
            "skill": "Power BI",
            "status": "matched",
            "required": True,
        }
    ]
    if experience_unknown:
        expected_matches.append(
            {"skill": qualification, "status": "unknown", "required": True}
        )
        assert result["professional_evaluation"]["complete"] is False
        assert result["recommendation"] != "SØK"
    else:
        assert result["professional_evaluation"]["complete"] is True
    assert result["requirement_matches"] == expected_matches

@pytest.mark.anyio
async def test_evaluate_arbeidsplassen_candidate_uses_structured_job_ad(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import (
        evaluate_arbeidsplassen_candidate,
    )

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                JobURL TEXT
            )
            """
        )

    candidate = {
        "title": "Systemforvalter",
        "url": (
            "https://example.test/"
            "api/v1/feedentry/entry-123"
        ),
        "content": "Arbeidsplassen candidate",
    }

    job_ad = {
        "position": "Systemforvalter",
        "company": "Example AS",
        "location": "Drammen",
        "deadline": "2026-12-15",
        "url": (
            "https://arbeidsplassen.nav.no/"
            "stillinger/stilling/job-123"
        ),
        "description": "Vi søker en systemforvalter.",
        "requirements": [],
    }

    class FakeArbeidsplassenProvider:
        def fetch_job_ad(
            self,
            feed_line,
        ):
            assert feed_line == candidate
            return job_ad

    result = await evaluate_arbeidsplassen_candidate(
        candidate,
        arbeidsplassen_provider=(
            FakeArbeidsplassenProvider()
        ),
        db_path=db_path,
        candidate_profile=None,
        today=date(2026, 12, 10),
    )

    assert result["duplicate"] is False
    assert result["continue_evaluation"] is True


@pytest.mark.anyio
async def test_evaluate_arbeidsplassen_candidate_structures_and_scores_description(
    monkeypatch,
):
    from src.arbeidsplassen_feed import ArbeidsplassenJobProvider
    from src.job_agent import evaluate_arbeidsplassen_candidate
    from src.services import job_evaluation

    feed_url = (
        "https://pam-stilling-feed.nav.no/"
        "api/v1/feedentry/python-example"
    )
    feed_ad = {
        "title": "Python Developer",
        "employer": {"name": "Example AS"},
        "workLocations": [{"municipal": "Drammen"}],
        "sourceurl": (
            "https://arbeidsplassen.nav.no/"
            "stillinger/stilling/python-example"
        ),
        "description": (
            "Kvalifikasjoner:\n"
            "- Erfaring med Python\n"
            "Arbeidsoppgaver:\n"
            "- Opplæring og veiledning av brukere"
        ),
    }
    normalizer = ArbeidsplassenJobProvider()

    class FakeArbeidsplassenProvider:
        def fetch_job_ad(self, candidate):
            assert candidate["url"] == feed_url
            return normalizer.normalize_feed_ad(feed_ad)

    monkeypatch.setattr(
        job_evaluation,
        "find_existing_job",
        lambda *args, **kwargs: None,
    )

    result = await evaluate_arbeidsplassen_candidate(
        {
            "source": "arbeidsplassen",
            "title": "Python Developer",
            "url": feed_url,
            "content": "Synthetic feed candidate",
        },
        arbeidsplassen_provider=FakeArbeidsplassenProvider(),
        db_path=None,
        candidate_profile={
            "skills": {
                "Python": {
                    "status": "documented",
                    "evidence": ["Technical skills: Python"],
                }
            }
        },
    )

    actual = {
        "requirement_matches": result.get("requirement_matches"),
        "requirements_match": result.get("requirements_match"),
        "professional_match": result.get("professional_match"),
        "technology_communication": result.get(
            "technology_communication"
        ),
        "raw_score": result.get("raw_score"),
        "known_weight": result.get("known_weight"),
        "job_score": result.get("job_score"),
        "recommendation": result.get("recommendation"),
        "verified": result.get("verified", "<missing>"),
    }

    assert actual == {
        "requirement_matches": [
            {
                "skill": "Python",
                "status": "matched",
                "required": True,
            },
            {
                "skill": "Erfaring med Python",
                "status": "unknown",
                "required": True,
            },
        ],
        "requirements_match": None,
        "professional_match": None,
        "technology_communication": 5,
        "raw_score": 5,
        "known_weight": 5,
        "job_score": None,
        "recommendation": None,
        "verified": True,
    }, f"Actual evaluation values: {actual!r}"


@pytest.mark.anyio
async def test_arbeidsplassen_candidate_recommends_at_minimum_known_weight(
    monkeypatch,
):
    from src.arbeidsplassen_feed import ArbeidsplassenJobProvider
    from src.job_agent import evaluate_arbeidsplassen_candidate
    from src.services import job_evaluation

    feed_url = (
        "https://pam-stilling-feed.nav.no/"
        "api/v1/feedentry/python-recommendation"
    )
    feed_ad = {
        "title": "Python Analyst",
        "employer": {"name": "Example AS"},
        "workLocations": [{"municipal": "Drammen"}],
        "sourceurl": (
            "https://arbeidsplassen.nav.no/"
            "stillinger/stilling/python-recommendation"
        ),
        "description": (
            "Kvalifikasjoner:\n"
            "- Kjennskap til Python\n"
            "Arbeidsoppgaver:\n"
            "- Opplæring og veiledning av brukere"
        ),
        "commute_minutes": 45,
    }
    normalizer = ArbeidsplassenJobProvider()

    class FakeArbeidsplassenProvider:
        def __init__(self, ad):
            self.ad = ad

        def fetch_job_ad(self, candidate):
            assert candidate["url"] == feed_url
            job_ad = normalizer.normalize_feed_ad(self.ad)
            job_ad["commute_minutes"] = self.ad.get(
                "commute_minutes"
            )
            return job_ad

    monkeypatch.setattr(
        job_evaluation,
        "find_existing_job",
        lambda *args, **kwargs: None,
    )
    candidate = {
        "source": "arbeidsplassen",
        "title": "Python Analyst",
        "url": feed_url,
        "content": "Synthetic feed candidate",
    }
    candidate_profile = {
        "skills": {
            "Python": {
                "status": "documented",
                "evidence": ["Technical skills: Python"],
            }
        }
    }

    result = await evaluate_arbeidsplassen_candidate(
        candidate,
        arbeidsplassen_provider=FakeArbeidsplassenProvider(
            feed_ad
        ),
        db_path=None,
        candidate_profile=candidate_profile,
    )
    incomplete_result = await evaluate_arbeidsplassen_candidate(
        candidate,
        arbeidsplassen_provider=FakeArbeidsplassenProvider(
            {
                **feed_ad,
                "description": "",
            }
        ),
        db_path=None,
        candidate_profile=candidate_profile,
    )

    assert result["requirements_match"] == 15
    assert result["professional_match"] == 30
    assert result["technology_communication"] == 5
    assert result["commute"] == 10
    assert result["known_weight"] == 60
    assert result["job_score"] == 100
    assert result["recommendation"] in ("SØK", "VURDER")
    assert result["verified"] is True
    assert incomplete_result["verified"] is False


@pytest.mark.anyio
async def test_evaluate_job_candidate_rejects_unverified_ad(
    tmp_path,
):
    import sqlite3

    from src.job_agent import evaluate_job_candidate
    from src.services.ego_browser import EgoBrowserReadResult

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    class FakePageReader:
        async def read_page(
            self,
            url: str,
            **kwargs,
        ):
            return EgoBrowserReadResult(
                task_space_id=1,
                page="job-page",
                title="FINN",
                url=url,
                snapshot=(
                    '{"browser-warning":{"content":"Hei"},'
                    '"onboarding.dialog":{"content":{}}}'
                ),
            )

    candidate = {
        "query": "systemforvalter Drammen",
        "title": "Systemforvalter",
        "url": "https://example.com/jobs/123",
        "content": "Systemforvalter i Drammen",
    }

    result = await evaluate_job_candidate(
        candidate,
        page_reader=FakePageReader(),
        db_path=db_path,
        candidate_profile={"skills": {}},
    )

    assert result["verified"] is False
    assert result["continue_evaluation"] is False
    assert result["recommendation"] is None


@pytest.mark.anyio
async def test_run_daily_job_search_searches_and_evaluates_new_candidate(
    tmp_path,
):
    import sqlite3

    from src.job_agent import run_daily_job_search
    from src.services.ego_browser import EgoBrowserReadResult
    from src.web_search import WebSearchResult

    db_path = tmp_path / "jobs.db"

    db = sqlite3.connect(db_path)
    db.execute(
        """
        CREATE TABLE Jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            JobURL TEXT
        )
        """
    )
    db.commit()
    db.close()

    class FakeWebSearchService:
        def search(
            self,
            query: str,
            time_range=None,
        ):
            return [
                WebSearchResult(
                    title="BI-konsulent",
                    url=(
                        "https://arbeidsplassen.nav.no/"
                        "stillinger/stilling/bi-123"
                    ),
                    content="Power BI og analyse",
                )
            ]

    class FakePageReader:
        async def read_page(
            self,
            url: str,
            **kwargs,
        ):
            return EgoBrowserReadResult(
                task_space_id=1,
                page="job-page",
                title="BI-konsulent",
                url=url,
                snapshot=(
                    "Stilling: BI-konsulent\n"
                    "Arbeidsgiver: Eksempel AS\n"
                    "Sted: Drammen\n"
                    "Kvalifikasjoner:\n"
                    "- Kjennskap til Power BI"
                ),
            )

    profile = {
        "preferred_roles": [
            "power_bi",
        ],
        "preferred_locations": [
            "Drammen",
        ],
        "excluded_locations": [
            "Østfold",
        ],
        "max_commute_minutes": 60,
    }

    candidate_profile = {
        "skills": {
            "Power BI": {
                "status": "documented",
                "evidence": [
                    "Data og BI: Power BI"
                ],
                "evidence_types": [
                    "competence"
                ],
            },
        },
    }

    results = await run_daily_job_search(
        profile,
        search_service=FakeWebSearchService(),
        page_reader=FakePageReader(),
        db_path=db_path,
        candidate_profile=candidate_profile,
    )

    assert len(results) == 1

    result = results[0]

    assert result["duplicate"] is False
    assert result["continue_evaluation"] is True
    assert result["requirements_match"] == 15
    assert result["professional_match"] == 30


@pytest.mark.anyio
async def test_run_daily_job_search_uses_injected_page_reader(monkeypatch, tmp_path):
    from types import SimpleNamespace

    import src.job_agent as module

    injected_page_reader = object()
    captured = {}

    monkeypatch.setattr(
        module,
        "search_jobs",
        lambda profile, search_service, db_path=None: [
            {
                "title": "Systemforvalter",
                "url": "https://example.com/job/123",
                "content": "Candidate",
                "query": "systemforvalter Drammen",
            }
        ],
    )

    async def fake_evaluate_job_candidate(
        candidate,
        page_reader,
        db_path,
        candidate_profile=None,
    ):
        captured["page_reader"] = page_reader
        return {"recommendation": "Vurder"}

    monkeypatch.setattr(
        module,
        "evaluate_job_candidate",
        fake_evaluate_job_candidate,
    )

    await module.run_daily_job_search(
        profile={"preferred_roles": ["systemforvalter"]},
        search_service=SimpleNamespace(),
        page_reader=injected_page_reader,
        db_path=tmp_path / "jobs.db",
    )

    assert captured["page_reader"] is injected_page_reader


def test_discovery_accepts_verified_employer_url_and_rejects_unknown_aggregator():
    from src.job_agent import is_allowed_discovery_url

    verified_url = "https://careers.example-employer.no/jobs/123"
    aggregator_url = "https://unknown-jobs.example/jobs/123"

    assert is_allowed_discovery_url(
        verified_url,
        verified_domains={"careers.example-employer.no"},
    )

    assert not is_allowed_discovery_url(
        aggregator_url,
        verified_domains={"careers.example-employer.no"},
    )


def test_discovery_accepts_webcruiter_only_when_explicitly_verified():
    from src.job_agent import is_allowed_discovery_url

    url = "https://example.webcruiter.com/Main/Recruit/Public/123456"

    assert is_allowed_discovery_url(
        url,
        verified_domains={"example.webcruiter.com"},
    )

    assert not is_allowed_discovery_url(
        url,
        verified_domains=set(),
    )


def test_discovery_accepts_subdomain_of_verified_employer_domain():
    from src.job_agent import is_allowed_discovery_url

    url = "https://careers.example-employer.no/jobs/123"

    assert is_allowed_discovery_url(
        url,
        verified_domains={"example-employer.no"},
    )


def test_discovery_rejects_domain_that_only_contains_verified_domain_name():
    from src.job_agent import is_allowed_discovery_url

    assert not is_allowed_discovery_url(
        "https://example-employer.no.unknown-jobs.example/jobs/123",
        verified_domains={"example-employer.no"},
    )

    assert not is_allowed_discovery_url(
        "https://fakeexample-employer.no/jobs/123",
        verified_domains={"example-employer.no"},
    )


def test_discovery_rejects_missing_hostname_and_empty_verified_domain():
    from src.job_agent import is_allowed_discovery_url

    assert not is_allowed_discovery_url(
        "/jobs/123",
        verified_domains={""},
    )
    assert not is_allowed_discovery_url(
        "https://unknown-jobs.example./jobs/123",
        verified_domains={""},
    )


def test_is_job_source_url_accepts_supported_job_sources():
    from src.job_agent import is_job_source_url

    assert is_job_source_url(
        "https://arbeidsplassen.nav.no/stillinger/stilling/123"
    ) is True

    assert is_job_source_url(
        "https://www.finn.no/job/ad/482060094"
    ) is True


def test_is_job_source_url_rejects_unrelated_sources():
    from src.job_agent import is_job_source_url

    assert is_job_source_url(
        "https://www.google.com/"
    ) is False

    assert is_job_source_url(
        "https://www.facebook.com/"
    ) is False


def test_is_job_source_url_rejects_fake_finn_domains():
    from src.job_agent import is_job_source_url

    assert is_job_source_url(
        "https://finn.no.example.com/job/ad/123"
    ) is False

    assert is_job_source_url(
        "https://fakefinn.no/job/ad/123"
    ) is False

    assert is_job_source_url(
        "https://example.com/finn.no/job/ad/123"
    ) is False


def test_find_job_advertisement_prefers_specific_ranked_ad():
    from src.job_agent import find_job_advertisement
    from src.web_search import WebSearchResult

    class FakeSearchService:
        def search(self, query, time_range=None):
            return [
                WebSearchResult(
                    title="Ledige stillinger i Vy",
                    url=(
                        "https://www.vy.no/vygruppen/"
                        "karriere-i-vy/ledige-stillinger"
                    ),
                    content="Ledige stillinger hos Vygruppen",
                ),
                WebSearchResult(
                    title=(
                        "Utvikler innen agentisk KI og "
                        "plattform - FINN.no"
                    ),
                    url="https://www.finn.no/job/ad/482308159",
                    content=(
                        "Vygruppen Utvikler innen agentisk "
                        "KI og plattform"
                    ),
                ),
            ]

    result = find_job_advertisement(
        position="Utvikler innen agentisk KI og plattform",
        company="Vygruppen",
        search_service=FakeSearchService(),
    )

    assert result["preferred"]["url"] == (
        "https://www.finn.no/job/ad/482308159"
    )


def test_find_job_advertisement_retries_with_primary_source_query():
    from src.job_agent import find_job_advertisement
    from src.web_search import WebSearchResult

    class FakeSearchService:
        def __init__(self):
            self.queries = []

        def search(self, query, time_range=None):
            self.queries.append(query)

            if query.startswith("site:finn.no/job"):
                return [
                    WebSearchResult(
                        title=(
                            "Utvikler innen agentisk KI og "
                            "plattform - FINN.no"
                        ),
                        url="https://www.finn.no/job/ad/482308159",
                        content=(
                            "Vygruppen Utvikler innen "
                            "agentisk KI og plattform"
                        ),
                    )
                ]

            return [
                WebSearchResult(
                    title="JERSEYS",
                    url=(
                        "https://buckeyecorner.com/"
                        "collections/jerseys"
                    ),
                    content="Ohio State apparel",
                )
            ]

    search_service = FakeSearchService()

    result = find_job_advertisement(
        position="Utvikler innen agentisk KI og plattform",
        company="Vygruppen",
        search_service=search_service,
    )

    assert result["preferred"]["url"] == (
        "https://www.finn.no/job/ad/482308159"
    )

    assert any(
        query.startswith("site:finn.no/job")
        for query in search_service.queries
    )


def test_find_job_advertisement_retries_with_job_context():
    from src.job_agent import find_job_advertisement
    from src.web_search import WebSearchResult

    class FakeSearchService:
        def __init__(self):
            self.queries = []

        def search(self, query, time_range=None):
            self.queries.append(query)

            if query.startswith("jobb stilling Vygruppen"):
                return [
                    WebSearchResult(
                        title=(
                            "Utvikler innen agentisk KI og "
                            "plattform - FINN.no"
                        ),
                        url="https://www.finn.no/job/ad/482308159",
                        content=(
                            "Vygruppen Utvikler innen "
                            "agentisk KI og plattform"
                        ),
                    )
                ]

            return [
                WebSearchResult(
                    title="Inches to centimeters",
                    url="https://example.com/inches",
                    content="Unit conversion",
                )
            ]

    service = FakeSearchService()

    result = find_job_advertisement(
        position="Utvikler innen agentisk KI og plattform",
        company="Vygruppen",
        search_service=service,
    )

    assert result["preferred"]["url"] == (
        "https://www.finn.no/job/ad/482308159"
    )

    assert any(
        query.startswith("jobb stilling Vygruppen")
        for query in service.queries
    )


def test_search_jobs_filters_results_to_supported_job_sources():
    from src.job_agent import search_jobs
    from src.web_search import WebSearchResult

    class FakeWebSearchService:
        def search(
            self,
            query: str,
            time_range=None,
        ):
            return [
                WebSearchResult(
                    title="Systemforvalter",
                    url=(
                        "https://arbeidsplassen.nav.no/"
                        "stillinger/stilling/123"
                    ),
                    content="Microsoft 365 og systemforvaltning",
                ),
                WebSearchResult(
                    title="Applikasjonsforvalter",
                    url="https://www.finn.no/job/ad/482060094",
                    content="Applikasjonsforvaltning og Azure",
                ),
                WebSearchResult(
                    title="Google",
                    url="https://www.google.com/",
                    content="Google",
                ),
                WebSearchResult(
                    title="Facebook",
                    url="https://www.facebook.com/",
                    content="Facebook",
                ),
            ]

    profile = {
        "preferred_roles": [
            "systemforvalter",
        ],
        "preferred_locations": [
            "Drammen",
        ],
        "excluded_locations": [
            "Østfold",
        ],
        "max_commute_minutes": 60,
    }

    results = search_jobs(
        profile,
        search_service=FakeWebSearchService(),
    )

    assert results == [
        {
            "query": "systemforvalter Drammen",
            "title": "Systemforvalter",
            "url": (
                "https://arbeidsplassen.nav.no/"
                "stillinger/stilling/123"
            ),
            "content": "Microsoft 365 og systemforvaltning",
        },
        {
            "query": "systemforvalter Drammen",
            "title": "Applikasjonsforvalter",
            "url": "https://www.finn.no/job/ad/482060094",
            "content": "Applikasjonsforvaltning og Azure",
        },
    ]


@pytest.mark.anyio
async def test_read_finn_result_page_candidates_uses_page_reader():
    from src.job_agent import read_finn_result_page_candidates
    from src.services.ego_browser import EgoBrowserReadResult

    result_page_url = (
        "https://www.finn.no/job/"
        "search?q=data+engineer"
    )

    class FakePageReader:
        def __init__(self):
            self.urls = []

        async def read_page(self, url):
            self.urls.append(url)

            return EgoBrowserReadResult(
                task_space_id=1,
                page="finn-search",
                title="Data Engineer | FINN Jobb",
                url=result_page_url,
                snapshot="""
                    <a href="/job/ad/9000000001">
                        Synthetic Data Engineer
                    </a>
                    <a href="/job/ad/9000000002">
                        Synthetic Employer B
                    </a>
                """,
            )

    page_reader = FakePageReader()

    result = await read_finn_result_page_candidates(
        query="data engineer Oslo",
        page_url=result_page_url,
        page_reader=page_reader,
        max_candidates=10,
    )

    assert page_reader.urls == [
        result_page_url,
    ]

    assert result == [
        {
            "source": "finn_result_page",
            "query": "data engineer Oslo",
            "url": "https://www.finn.no/job/ad/9000000001",
        },
        {
            "source": "finn_result_page",
            "query": "data engineer Oslo",
            "url": "https://www.finn.no/job/ad/9000000002",
        },
    ]


def test_discover_finn_result_page_candidates_returns_limited_candidates():
    from src.job_agent import discover_finn_result_page_candidates

    snapshot = """
    <a href="/job/ad/9000000001">Synthetic Data Engineer</a>
    <a href="/job/ad/9000000002">Synthetic Employer B</a>
    <a href="/job/ad/9000000003">Data Engineer</a>
    """

    result = discover_finn_result_page_candidates(
        query="data engineer Oslo",
        page_url=(
            "https://www.finn.no/job/"
            "search?q=data+engineer"
        ),
        snapshot=snapshot,
        max_candidates=2,
    )

    assert result == [
        {
            "source": "finn_result_page",
            "query": "data engineer Oslo",
            "url": "https://www.finn.no/job/ad/9000000001",
        },
        {
            "source": "finn_result_page",
            "query": "data engineer Oslo",
            "url": "https://www.finn.no/job/ad/9000000002",
        },
    ]


def test_discover_finn_result_page_candidates_returns_empty_for_empty_page():
    from src.job_agent import discover_finn_result_page_candidates

    result = discover_finn_result_page_candidates(
        query="data engineer Oslo",
        page_url="https://www.finn.no/job/search?q=data+engineer",
        snapshot="<html><body>Ingen annonser</body></html>",
    )

    assert result == []


@pytest.mark.parametrize(
    "max_candidates",
    [
        0,
        -1,
        True,
        "10",
    ],
)
def test_discover_finn_result_page_candidates_rejects_invalid_limit(
    max_candidates,
):
    from src.job_agent import discover_finn_result_page_candidates

    with pytest.raises(
        ValueError,
        match="positive integer",
    ):
        discover_finn_result_page_candidates(
            query="data engineer Oslo",
            page_url="https://www.finn.no/job/search?q=data+engineer",
            snapshot='<a href="/job/ad/9000000001">Synthetic Employer A</a>',
            max_candidates=max_candidates,
        )


def test_is_finn_job_search_url_accepts_only_real_finn_search_pages():
    from src.job_agent import is_finn_job_search_url

    assert is_finn_job_search_url(
        "https://www.finn.no/job/search?q=data+engineer"
    ) is True

    assert is_finn_job_search_url(
        "https://www.finn.no/job/search"
    ) is True

    assert is_finn_job_search_url(
        "https://www.finn.no/job/ad/9000000001"
    ) is False

    assert is_finn_job_search_url(
        "https://www.finn.no/job/company/5304"
    ) is False

    assert is_finn_job_search_url(
        "https://finn.no.example.com/job/search"
    ) is False

    assert is_finn_job_search_url(
        "https://fakefinn.no/job/search"
    ) is False


def test_extract_finn_job_ad_urls_finds_synthetic_ads():
    from src.job_agent import extract_finn_job_ad_urls

    snapshot = """
    <a href="/job/ad/9000000001">
        Synthetic Data Engineer
    </a>
    <a href="https://www.finn.no/job/ad/9000000002">
        Data Engineer
    </a>
    <a href="/job/search?q=data+engineer">
        Flere stillinger
    </a>
    """

    assert extract_finn_job_ad_urls(
        page_url=(
            "https://www.finn.no/job/"
            "search?q=data+engineer"
        ),
        snapshot=snapshot,
    ) == [
        "https://www.finn.no/job/ad/9000000001",
        "https://www.finn.no/job/ad/9000000002",
    ]


def test_extract_finn_job_ad_urls_deduplicates_and_normalizes():
    from src.job_agent import extract_finn_job_ad_urls

    snapshot = """
    <a href="/job/ad/9000000001?utm_source=test">
        Synthetic Employer A
    </a>
    <a href="https://www.finn.no/job/ad/9000000001">
        Synthetic Employer A duplicate
    </a>
    <a href="/job/ad/9000000002?foo=bar">
        Synthetic Employer B
    </a>
    """

    assert extract_finn_job_ad_urls(
        page_url="https://www.finn.no/job/search?q=data+engineer",
        snapshot=snapshot,
    ) == [
        "https://www.finn.no/job/ad/9000000001",
        "https://www.finn.no/job/ad/9000000002",
    ]


def test_extract_finn_job_ad_urls_rejects_invalid_sources():
    from src.job_agent import extract_finn_job_ad_urls

    snapshot = """
    <a href="https://finn.no.example.com/job/ad/111">
        Fake
    </a>
    <a href="https://fakefinn.no/job/ad/222">
        Fake
    </a>
    <a href="https://example.com/finn.no/job/ad/333">
        Fake
    </a>
    <a href="/job/search?q=data+engineer">
        Search page
    </a>
    <a href="/job/company/5304">
        Company page
    </a>
    <a href="/job/ad/not-a-number">
        Invalid ad
    </a>
    """

    assert extract_finn_job_ad_urls(
        page_url="https://www.finn.no/job/search",
        snapshot=snapshot,
    ) == []


def test_extract_finn_job_ad_urls_preserves_result_order():
    from src.job_agent import extract_finn_job_ad_urls

    snapshot = """
    <a href="/job/ad/9000000002">Synthetic Employer B</a>
    <a href="/job/ad/9000000001">Synthetic Employer A</a>
    """

    assert extract_finn_job_ad_urls(
        page_url="https://www.finn.no/job/search",
        snapshot=snapshot,
    ) == [
        "https://www.finn.no/job/ad/9000000002",
        "https://www.finn.no/job/ad/9000000001",
    ]


def test_is_job_source_url_accepts_direct_job_ad_urls():
    from src.job_agent import is_job_source_url

    assert is_job_source_url(
        "https://www.finn.no/job/ad/482060094"
    ) is True

    assert is_job_source_url(
        "https://arbeidsplassen.nav.no/stillinger/stilling/123"
    ) is True


def test_is_job_source_url_rejects_finn_non_ad_pages():
    from src.job_agent import is_job_source_url

    assert is_job_source_url(
        "https://www.finn.no/job/company/5304"
    ) is False

    assert is_job_source_url(
        "https://www.finn.no/job/search"
    ) is False

    assert is_job_source_url(
        "https://www.finn.no/job/search?location=drammen"
    ) is False


def test_is_job_source_url_rejects_arbeidsplassen_search_pages():
    from src.job_agent import is_job_source_url

    assert is_job_source_url(
        "https://arbeidsplassen.nav.no/stillinger"
    ) is False

    assert is_job_source_url(
        "https://arbeidsplassen.nav.no/stillinger?counties=BUSKERUD"
    ) is False

def test_structure_job_advertisement_extracts_position_from_finn_html():
    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    html = (
        "<!DOCTYPE html>"
        '<html lang="nb">'
        "<head>"
        "<title>"
        "Teknisk systemforvalter ERP | FINN.no"
        "</title>"
        '<meta content="481788180" name="adid">'
        "</head>"
        "<body></body>"
        "</html>"
    )

    result = structure_job_advertisement(html)

    assert result["position"] == "Teknisk systemforvalter ERP"


def test_structure_job_advertisement_extracts_finn_jobposting_json_ld():
    import json

    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    job_posting = {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Teknisk systemforvalter ERP",
        "hiringOrganization": {
            "@type": "Organization",
            "name": "Etterretningstjenesten",
        },
        "jobLocation": {
            "@type": "Place",
            "address": {
                "@type": "PostalAddress",
                "addressLocality": "Oslo",
                "postalCode": "0154",
            },
        },
        "validThrough": "2026-12-10",
    }

    html = (
        '<script type="application/ld+json">'
        + json.dumps(
            {"script:ld+json": job_posting},
            ensure_ascii=False,
        )
        + "</script>"
    )

    result = structure_job_advertisement(html)

    assert result["position"] == "Teknisk systemforvalter ERP"
    assert result["company"] == "Etterretningstjenesten"
    assert result["location"] == "Oslo"
    assert result["deadline"] == "2026-12-10"


def test_structure_job_advertisement_extracts_required_from_finn_description():
    import json

    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    job_posting = {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Teknisk systemforvalter ERP",
        "description": (
            "<h3>Kvalifikasjoner</h3>"
            "<p><strong>"
            "Stillingen har følgende krav som må innfris "
            "for å bli vurdert som aktuell søker:"
            "</strong></p>"
            "<p>For begge:</p>"
            "<ul>"
            "<li>Erfaring med ERP-løsninger</li>"
            "<li>Erfaring innen teknisk systemforvaltning</li>"
            "<li>Erfaring med SQL</li>"
            "</ul>"
            "<p><strong>"
            "I tillegg er det ønskelig om du har:"
            "</strong></p>"
            "<ul>"
            "<li>Erfaring med prosessforbedring</li>"
            "</ul>"
            "<h3>Personlige egenskaper</h3>"
        ),
    }

    snapshot = (
        '<script type="application/ld+json">'
        + json.dumps(
            {"script:ld+json": job_posting},
            ensure_ascii=False,
        )
        + "</script>"
    )

    result = structure_job_advertisement(snapshot)

    assert result["required"] == [
        "Erfaring med ERP-løsninger",
        "Erfaring innen teknisk systemforvaltning",
        "Erfaring med SQL",
    ]


def test_structure_job_advertisement_extracts_requirements_from_finn_description():
    import json

    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    job_posting = {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Teknisk systemforvalter ERP",
        "description": (
            "<h3>Kvalifikasjoner</h3>"
            "<p><strong>"
            "Stillingen har følgende krav som må innfris "
            "for å bli vurdert som aktuell søker:"
            "</strong></p>"
            "<p>For begge:</p>"
            "<ul>"
            "<li>Erfaring med ERP-løsninger</li>"
            "<li>Erfaring innen teknisk systemforvaltning</li>"
            "<li>Erfaring med SQL</li>"
            "</ul>"
            "<p><strong>"
            "I tillegg er det ønskelig om du har:"
            "</strong></p>"
            "<ul>"
            "<li>Erfaring med prosessforbedring</li>"
            "</ul>"
            "<h3>Personlige egenskaper</h3>"
        ),
    }

    snapshot = (
        '<script type="application/ld+json">'
        + json.dumps(
            {"script:ld+json": job_posting},
            ensure_ascii=False,
        )
        + "</script>"
    )

    result = structure_job_advertisement(snapshot)

    assert result["requirements"] == [
        {
            "skill": "ERP-løsninger",
            "required": True,
        },
        {
            "skill": "SQL",
            "required": True,
        },
    ]


def test_structure_job_advertisement_extracts_html_escaped_finn_jobposting_json_ld():
    import html
    import json

    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    job_posting = {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Teknisk systemforvalter ERP",
        "hiringOrganization": {
            "@type": "Organization",
            "name": "Etterretningstjenesten",
        },
        "jobLocation": {
            "@type": "Place",
            "address": {
                "@type": "PostalAddress",
                "addressLocality": "Oslo",
            },
        },
        "validThrough": "2026-12-10",
    }

    payload = json.dumps(
        {"script:ld+json": job_posting},
        ensure_ascii=False,
    )

    snapshot = (
        '<script type="application/ld+json">'
        + html.escape(payload)
        + "</script>"
    )

    result = structure_job_advertisement(snapshot)

    assert result["position"] == "Teknisk systemforvalter ERP"
    assert result["company"] == "Etterretningstjenesten"
    assert result["location"] == "Oslo"
    assert result["deadline"] == "2026-12-10"


def test_structure_job_advertisement_skips_non_jobposting_json_ld():
    import html
    import json

    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    breadcrumb = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [],
    }

    job_posting = {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Teknisk systemforvalter ERP",
        "hiringOrganization": {
            "@type": "Organization",
            "name": "Etterretningstjenesten",
        },
        "jobLocation": {
            "@type": "Place",
            "address": {
                "@type": "PostalAddress",
                "addressLocality": "Oslo",
            },
        },
        "validThrough": "2026-12-10",
    }

    def script(payload):
        encoded = html.escape(
            json.dumps(
                {"script:ld+json": payload},
                ensure_ascii=False,
            )
        )
        return (
            '<script type="application/ld+json">'
            + encoded
            + "</script>"
        )

    snapshot = script(breadcrumb) + script(job_posting)

    result = structure_job_advertisement(snapshot)

    assert result["position"] == "Teknisk systemforvalter ERP"
    assert result["company"] == "Etterretningstjenesten"
    assert result["location"] == "Oslo"
    assert result["deadline"] == "2026-12-10"


def test_structure_job_advertisement_extracts_position_from_finn_snapshot():
    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    snapshot = """
    container "Jobbdetaljer"
      container
        text "JOTUN"
      container
        heading
          text "Group IT Project Manager"
        container
          text "Fast stilling"
          text "Heltid"
          text "Sandefjord"
    """

    result = structure_job_advertisement(snapshot)

    assert result["position"] == "Group IT Project Manager"


def test_structure_job_advertisement_extracts_company_from_finn_snapshot():
    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    snapshot = """
    container "Jobbdetaljer"
      container
        container
          anchor "JOTUN logo"
            image
          text "JOTUN"
        container
          button
            text "Legg til som favoritt"
      container
        heading
          text "Group IT Project Manager"
    """

    result = structure_job_advertisement(snapshot)

    assert result["company"] == "JOTUN"


def test_structure_job_advertisement_extracts_location_from_finn_snapshot():
    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    snapshot = """
    container "Jobbdetaljer"
      container
        text "JOTUN"
      container
        heading
          text "Group IT Project Manager"
        container
          text "Fast stilling"
          text "∙"
          text "Heltid"
          text "∙"
          text "Sandefjord"
        unordered_list
          list_item
            text "Søknadsfrist"
    """

    result = structure_job_advertisement(snapshot)

    assert result["location"] == "Sandefjord"


def test_structure_job_advertisement_extracts_deadline_from_finn_snapshot():
    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    snapshot = """
    container "Jobbdetaljer"
      container
        heading
          text "Group IT Project Manager"
        container
          text "Fast stilling"
          text "Heltid"
          text "Sandefjord"
        unordered_list
          list_item
            text "Søknadsfrist"
            container
              text "3."
              text "1.2027"
          list_item
            text "Arbeidsspråk"
            container
              text "Engelsk"
    """

    result = structure_job_advertisement(snapshot)

    assert result["deadline"] == "3.1.2027"


def test_structure_job_advertisement_extracts_qualifications_from_finn_snapshot():
    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    snapshot = """
    heading
    text "Kvalifikasjoner"
    unordered_list
    list_item
    text "BSc degree or higher within IT related subjects"
    list_item
    text "Minimum 5 years of experience as an IT project manager"
    list_item
    text "Knowledge of AGILE and waterfall methodologies"
    heading
    text "Vi tilbyr"
    """

    result = structure_job_advertisement(snapshot)

    assert result["required"] == [
        "BSc degree or higher within IT related subjects",
        "Minimum 5 years of experience as an IT project manager",
        "Knowledge of AGILE and waterfall methodologies",
    ]


def test_structure_job_advertisement_parses_english_experience_requirement_from_finn_snapshot():
    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    snapshot = """
    heading
      text "Kvalifikasjoner"
    unordered_list
      list_item
        text "Minimum 5 years of experience as an IT project manager"
    heading
      text "Vi tilbyr"
    """

    result = structure_job_advertisement(snapshot)

    assert result["requirements"] == [
        {
            "skill": "IT project manager",
            "minimum_years": 5,
            "required": True,
        }
    ]


def test_create_job_agent_runtime_preserves_injected_page_reader():
    from src.job_agent import create_job_agent_runtime

    class FakeSearchService:
        pass

    class FakePageReader:
        async def read_page(self, url):
            return None

    search_service = FakeSearchService()
    page_reader = FakePageReader()

    runtime = create_job_agent_runtime(
        search_service=search_service,
        page_reader=page_reader,
        db_path="jobs.db",
    )

    assert runtime.search_service is search_service
    assert runtime.page_reader is page_reader
    assert runtime.db_path == "jobs.db"


def test_create_job_agent_runtime_uses_configured_dependencies(monkeypatch):
    import src.job_agent as module

    monkeypatch.setenv("JOBAGENT_READONLY_NETWORK_ENABLED", "true")
    class FakeSearchService:
        pass

    class FakePageReader:
        async def read_page(self, url):
            return None

    search_service = FakeSearchService()
    page_reader = FakePageReader()

    monkeypatch.setenv(
        "JOB_AGENT_DB_PATH",
        "/job-agent/jobs.db",
    )
    monkeypatch.setattr(
        module,
        "create_job_search_service",
        lambda: search_service,
    )
    monkeypatch.setattr(
        module,
        "ReadOnlyJobPageReader",
        lambda: page_reader,
    )

    runtime = module.create_job_agent_runtime()

    assert runtime.search_service is search_service
    assert runtime.page_reader is page_reader
    assert runtime.db_path == "/job-agent/jobs.db"


@pytest.mark.anyio
async def test_job_agent_runtime_runs_daily_search(monkeypatch):
    from src.job_agent import create_job_agent_runtime

    class FakeSearchService:
        pass

    class FakePageReader:
        async def read_page(self, url):
            return None

    search_service = FakeSearchService()
    page_reader = FakePageReader()
    calls = []

    async def fake_run_daily_job_search(
        profile,
        search_service,
        page_reader,
        db_path,
        candidate_profile=None,
    ):
        calls.append(
            {
                "profile": profile,
                "search_service": search_service,
                "page_reader": page_reader,
                "db_path": db_path,
                "candidate_profile": candidate_profile,
            }
        )
        return [{"recommendation": "SØK"}]

    monkeypatch.setattr(
        "src.job_agent.run_daily_job_search",
        fake_run_daily_job_search,
    )

    runtime = create_job_agent_runtime(
        search_service=search_service,
        page_reader=page_reader,
        db_path="jobs.db",
    )

    profile = {
        "preferred_roles": ["systemforvalter"],
        "preferred_locations": ["Drammen"],
    }

    results = await runtime.run_daily_search(profile)

    assert results == [{"recommendation": "SØK"}]
    assert calls[0]["search_service"] is search_service
    assert calls[0]["page_reader"] is page_reader
    assert calls[0]["db_path"] == "jobs.db"
    assert calls[0]["profile"] == profile


@pytest.mark.anyio
async def test_job_agent_runtime_uses_default_profile_when_none_provided(
    monkeypatch,
):
    import src.job_agent as module

    class FakePageReader:
        async def read_page(self, url):
            return None

    expected_profile = {
        "preferred_roles": ["systemforvalter"],
        "preferred_locations": ["Drammen"],
    }

    monkeypatch.setattr(
        module,
        "default_job_search_profile",
        lambda: expected_profile,
    )

    calls = []

    async def fake_run_daily_job_search(
        profile,
        search_service,
        page_reader,
        db_path,
        candidate_profile=None,
    ):
        calls.append(profile)
        return []

    monkeypatch.setattr(
        module,
        "run_daily_job_search",
        fake_run_daily_job_search,
    )

    runtime = module.create_job_agent_runtime(
        search_service=object(),
        page_reader=FakePageReader(),
        db_path="jobs.db",
    )

    results = await runtime.run_daily_search()

    assert results == []
    assert calls == [expected_profile]


@pytest.mark.anyio
async def test_job_agent_runtime_passes_candidate_profile(monkeypatch):
    from src.job_agent import create_job_agent_runtime

    class FakePageReader:
        async def read_page(self, url):
            return None

    candidate_profile = {
        "skills": ["Power BI", "SQL"],
    }

    captured = {}

    async def fake_run_daily_job_search(
        profile,
        search_service,
        page_reader,
        db_path,
        candidate_profile=None,
    ):
        captured["candidate_profile"] = candidate_profile
        return []

    monkeypatch.setattr(
        "src.job_agent.run_daily_job_search",
        fake_run_daily_job_search,
    )

    runtime = create_job_agent_runtime(
        search_service=object(),
        page_reader=FakePageReader(),
        db_path="jobs.db",
    )

    await runtime.run_daily_search(
        {
            "preferred_roles": ["systemforvalter"],
            "preferred_locations": ["Drammen"],
        },
        candidate_profile=candidate_profile,
    )

    assert captured["candidate_profile"] is candidate_profile


def test_create_job_agent_runtime_requires_page_reader_with_read_page():
    from src.job_agent import create_job_agent_runtime

    class InvalidPageReader:
        pass

    with pytest.raises(
        TypeError,
        match="page_reader must provide read_page",
    ):
        create_job_agent_runtime(
            search_service=object(),
            page_reader=InvalidPageReader(),
            db_path="jobs.db",
        )


@pytest.mark.anyio
async def test_job_agent_runtime_readiness_reports_ready(
    monkeypatch,
    tmp_path,
):
    import src.job_agent as module

    db_path = tmp_path / "jobs.db"
    db_path.write_bytes(b"database")

    cv_path = tmp_path / "candidate.docx"
    cv_path.write_bytes(b"cv")

    monkeypatch.setenv(
        "JOB_AGENT_CV_PATH",
        str(cv_path),
    )

    class FakeSearchService:
        pass

    class FakePageReader:
        async def read_page(self, url):
            return None

        async def health(self):
            return type(
                "Health",
                (),
                {
                    "status": "ok",
                },
            )()

    runtime = module.create_job_agent_runtime(
        search_service=FakeSearchService(),
        page_reader=FakePageReader(),
        db_path=db_path,
    )

    readiness = await runtime.readiness()

    assert readiness["ready"] is True
    assert readiness["database"] is True
    assert readiness["cv"] is True
    assert readiness["page_reader"] is True


@pytest.mark.anyio
async def test_job_agent_runtime_readiness_supports_generic_page_reader(
    monkeypatch,
    tmp_path,
):
    import src.job_agent as module

    db_path = tmp_path / "jobs.db"
    db_path.touch()

    cv_path = tmp_path / "candidate.docx"
    cv_path.touch()

    monkeypatch.setenv(
        "JOB_AGENT_CV_PATH",
        str(cv_path),
    )

    class FakeHealth:
        status = "ok"

    class FakePageReader:
        async def read_page(self, url):
            return None

        async def health(self):
            return FakeHealth()

    runtime = module.create_job_agent_runtime(
        search_service=object(),
        page_reader=FakePageReader(),
        db_path=db_path,
    )

    result = await runtime.readiness()

    assert result["ready"] is True
    assert result["database"] is True
    assert result["cv"] is True
    assert result["page_reader"] is True


@pytest.mark.anyio
async def test_job_agent_runtime_readiness_reports_not_ready_when_bridge_is_unavailable(
    monkeypatch,
    tmp_path,
):
    import src.job_agent as module

    db_path = tmp_path / "jobs.db"
    db_path.write_bytes(b"database")

    cv_path = tmp_path / "candidate.docx"
    cv_path.write_bytes(b"cv")

    monkeypatch.setenv(
        "JOB_AGENT_CV_PATH",
        str(cv_path),
    )

    class FakeSearchService:
        pass

    class UnavailablePageReader:
        async def read_page(self, url):
            return None

        async def health(self):
            raise RuntimeError("bridge unavailable")

    runtime = module.create_job_agent_runtime(
        search_service=FakeSearchService(),
        page_reader=UnavailablePageReader(),
        db_path=db_path,
    )

    readiness = await runtime.readiness()

    assert readiness["ready"] is False
    assert readiness["database"] is True
    assert readiness["cv"] is True
    assert readiness["page_reader"] is False


@pytest.mark.anyio
async def test_job_agent_runtime_readiness_reports_not_ready_when_database_is_missing(
    monkeypatch,
    tmp_path,
):
    import src.job_agent as module

    cv_path = tmp_path / "candidate.docx"
    cv_path.write_bytes(b"cv")

    monkeypatch.setenv(
        "JOB_AGENT_CV_PATH",
        str(cv_path),
    )

    class FakeSearchService:
        pass

    class HealthyPageReader:
        async def read_page(self, url):
            return None

        async def health(self):
            return type(
                "Health",
                (),
                {
                    "status": "ok",
                    "ego_browser_found": True,
                    "api_key_configured": True,
                },
            )()

    runtime = module.create_job_agent_runtime(
        search_service=FakeSearchService(),
        page_reader=HealthyPageReader(),
        db_path=tmp_path / "missing.db",
    )

    readiness = await runtime.readiness()

    assert readiness["ready"] is False
    assert readiness["database"] is False
    assert readiness["cv"] is True
    assert readiness["page_reader"] is True


@pytest.mark.anyio
async def test_job_agent_runtime_readiness_reports_not_ready_when_cv_is_missing(
    monkeypatch,
    tmp_path,
):
    import src.job_agent as module

    db_path = tmp_path / "jobs.db"
    db_path.write_bytes(b"database")

    monkeypatch.setenv(
        "JOB_AGENT_CV_PATH",
        str(tmp_path / "missing.docx"),
    )

    class FakeSearchService:
        pass

    class HealthyPageReader:
        async def read_page(self, url):
            return None

        async def health(self):
            return type(
                "Health",
                (),
                {
                    "status": "ok",
                    "ego_browser_found": True,
                    "api_key_configured": True,
                },
            )()

    runtime = module.create_job_agent_runtime(
        search_service=FakeSearchService(),
        page_reader=HealthyPageReader(),
        db_path=db_path,
    )

    readiness = await runtime.readiness()

    assert readiness["ready"] is False
    assert readiness["database"] is True
    assert readiness["cv"] is False
    assert readiness["page_reader"] is True


def test_find_jobs_by_text_finds_job_by_company_name(tmp_path):
    import sqlite3

    from src.job_agent import find_jobs_by_text

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Applied,
                Status
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                106,
                (
                    "Prosjektrådgiver analyse og "
                    "beslutningsstøtte"
                ),
                "Ruter",
                0,
                "Vurderes",
            ),
        )

    result = find_jobs_by_text(
        db_path=db_path,
        query="Ruter",
    )

    assert result == [
        {
            "JobID": 106,
            "Position": (
                "Prosjektrådgiver analyse og "
                "beslutningsstøtte"
            ),
            "CompanyName": "Ruter",
            "Applied": 0,
            "Status": "Vurderes",
            "DateApplied": None,
        }
    ]


def test_find_jobs_by_text_matches_position_and_orders_results(tmp_path):
    import sqlite3

    from src.job_agent import find_jobs_by_text

    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT,
                CompanyName TEXT,
                Applied INTEGER,
                Status TEXT,
                DateApplied DATE
            )
            """
        )
        connection.executemany(
            "INSERT INTO jobs (JobID, Position, CompanyName) VALUES (?, ?, ?)",
            [
                (1, "Systemforvalter", "Example AS"),
                (2, "IT-konsulent", "Example AS"),
                (3, "Senior systemforvalter", "Other AS"),
            ],
        )

    result = find_jobs_by_text(db_path, "  SYSTEMFORVALTER  ")

    assert [job["JobID"] for job in result] == [3, 1]
    assert find_jobs_by_text(db_path, "   ") == []
    assert find_jobs_by_text(db_path, "missing") == []


def test_find_jobs_by_text_returns_all_matching_jobs(tmp_path):
    import sqlite3

    from src.job_agent import find_jobs_by_text

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE
            )
            """
        )

        connection.executemany(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Applied,
                Status
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    106,
                    "Prosjektrådgiver analyse og beslutningsstøtte",
                    "Ruter",
                    0,
                    "Vurderes",
                ),
                (
                    121,
                    "Systemforvalter",
                    "Ruter",
                    0,
                    "Vurderes",
                ),
            ],
        )

    result = find_jobs_by_text(
        db_path=db_path,
        query="Ruter",
    )

    assert [job["JobID"] for job in result] == [
        121,
        106,
    ]


def test_mark_job_as_applied_updates_status_and_date(tmp_path):
    import sqlite3

    from src.job_agent import mark_job_as_applied

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Applied,
                Status
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                116,
                "End User Support Analyst",
                "Clarksons Norway AS",
                0,
                "Vurderes",
            ),
        )

    result = mark_job_as_applied(
        job_id=116,
        date_applied="2026-12-07",
        db_path=db_path,
    )

    with sqlite3.connect(db_path) as connection:
        row = connection.execute(
            """
            SELECT Applied, Status, DateApplied
            FROM jobs
            WHERE JobID = ?
            """,
            (116,),
        ).fetchone()

    assert row == (1, "Søkt", "2026-12-07")
    assert result["JobID"] == 116
    assert result["Applied"] == 1
    assert result["Status"] == "Søkt"
    assert result["DateApplied"] == "2026-12-07"


def test_mark_job_as_applied_rejects_unknown_job_id(tmp_path):
    import sqlite3

    import pytest

    from src.job_agent import mark_job_as_applied

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE
            )
            """
        )

    with pytest.raises(ValueError, match="job"):
        mark_job_as_applied(
            job_id=999,
            date_applied="2026-12-07",
            db_path=db_path,
        )

    with sqlite3.connect(db_path) as connection:
        rows = connection.execute(
            "SELECT * FROM jobs"
        ).fetchall()

    assert rows == []


def test_add_job_candidate_inserts_new_job(tmp_path):
    import sqlite3

    from src.job_agent import add_job_candidate

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes'
            )
            """
        )

    result = add_job_candidate(
        db_path=db_path,
        position="Utvikler - agentisk KI og plattform",
        company_name="Vygruppen",
        location="Oslo",
        deadline=None,
        job_url="https://example.com/jobs/vy-agentisk-ki",
    )

    with sqlite3.connect(db_path) as connection:
        row = connection.execute(
            """
            SELECT
                Position,
                CompanyName,
                Location,
                Deadline,
                JobURL,
                Applied,
                Status
            FROM jobs
            """
        ).fetchone()

    assert row == (
        "Utvikler - agentisk KI og plattform",
        "Vygruppen",
        "Oslo",
        None,
        "https://example.com/jobs/vy-agentisk-ki",
        0,
        "Vurderes",
    )

    assert result["Position"] == "Utvikler - agentisk KI og plattform"
    assert result["CompanyName"] == "Vygruppen"
    assert result["Applied"] == 0
    assert result["Status"] == "Vurderes"


def test_add_job_candidate_rejects_duplicate_job_url(tmp_path):
    import sqlite3

    import pytest

    from src.job_agent import add_job_candidate

    db_path = tmp_path / "jobs.db"
    job_url = "https://example.com/jobs/vy-agentisk-ki"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes'
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                Position,
                CompanyName,
                Location,
                JobURL,
                Applied,
                Status
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "Utvikler - agentisk KI og plattform",
                "Vygruppen",
                "Oslo",
                job_url,
                0,
                "Vurderes",
            ),
        )

    with pytest.raises(
        ValueError,
        match="duplicate",
    ):
        add_job_candidate(
            db_path=db_path,
            position="Utvikler - agentisk KI og plattform",
            company_name="Vygruppen",
            location="Oslo",
            deadline=None,
            job_url=job_url,
        )

    with sqlite3.connect(db_path) as connection:
        count = connection.execute(
            """
            SELECT COUNT(*)
            FROM jobs
            WHERE JobURL = ?
            """,
            (job_url,),
        ).fetchone()[0]

    assert count == 1


def test_add_job_candidate_serializes_date_before_sqlite_write(
    tmp_path,
    monkeypatch,
):
    import sqlite3
    from datetime import date

    import src.job_agent as module

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes'
            )
            """
        )

    real_connect = sqlite3.connect
    observed = {}

    class RecordingConnection:
        def __init__(self, connection):
            self._connection = connection

        def __enter__(self):
            self._connection.__enter__()
            return self

        def __exit__(self, *args):
            return self._connection.__exit__(*args)

        @property
        def row_factory(self):
            return self._connection.row_factory

        @row_factory.setter
        def row_factory(self, value):
            self._connection.row_factory = value

        def execute(self, sql, parameters=()):
            if "INSERT INTO jobs" in sql:
                observed["parameters"] = parameters

            return self._connection.execute(
                sql,
                parameters,
            )

    def recording_connect(*args, **kwargs):
        return RecordingConnection(
            real_connect(*args, **kwargs)
        )

    monkeypatch.setattr(
        sqlite3,
        "connect",
        recording_connect,
    )

    module.add_job_candidate(
        db_path=db_path,
        position="Systemforvalter",
        company_name="Example AS",
        location="Drammen",
        deadline=date(2026, 12, 10),
        job_url="https://example.com/jobs/systemforvalter",
    )

    assert observed["parameters"][3] == "2026-12-10"
    assert isinstance(
        observed["parameters"][3],
        str,
    )


def test_get_job_action_queue_includes_unapplied_job_due_in_two_days(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import get_job_action_queue

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                90,
                "Rådgiver IT",
                "Eksempel AS",
                "2026-12-10",
                0,
                "Vurderes",
                "Høy",
            ),
        )

    result = get_job_action_queue(
        db_path=db_path,
        today=date(2026, 12, 8),
    )

    assert len(result) == 1
    assert result[0]["JobID"] == 90
    assert result[0]["Status"] == "Vurderes"
    assert result[0]["Deadline"] == "2026-12-10"


def test_high_priority_job_enters_action_queue_eight_days_before_deadline(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import get_job_action_queue

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                1000001,
                'Synthetic Application Administrator',
                'Synthetic Employer A',
                "2026-12-22",
                0,
                "Vurderes",
                "Power Platform, Power BI og AI.",
                "Høy",
            ),
        )

    jobs = get_job_action_queue(
        db_path=db_path,
        today=date(2026, 12, 14),
    )

    assert [job["JobID"] for job in jobs] == [1000001]


def test_get_job_action_queue_excludes_applied_jobs(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import get_job_action_queue

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                116,
                "End User Support Analyst",
                "Clarksons Norway AS",
                "2026-12-09",
                1,
                "Søkt",
                "Høy",
            ),
        )

    result = get_job_action_queue(
        db_path=db_path,
        today=date(2026, 12, 8),
    )

    assert result == []


def test_get_job_action_queue_excludes_expired_job(tmp_path):
    import sqlite3
    from datetime import date

    from src.job_agent import get_job_action_queue

    db_path = tmp_path / "jobs.db"

    connection = sqlite3.connect(db_path)
    connection.execute(
        """
        CREATE TABLE jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            Deadline DATE,
            JobURL TEXT,
            Applied INTEGER DEFAULT 0,
            Status TEXT DEFAULT 'Vurderes',
            Notes TEXT,
            Priority TEXT
        )
        """
    )
    connection.execute(
        """
        INSERT INTO jobs (
            Position,
            CompanyName,
            Deadline,
            JobURL,
            Applied,
            Status,
            Priority
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "IT-konsulent",
            "Example AS",
            "2026-12-10",
            "https://example.com/jobs/expired",
            0,
            "Vurderes",
            "Høy",
        ),
    )
    connection.commit()
    connection.close()

    result = get_job_action_queue(
        db_path=db_path,
        today=date(2026, 12, 11),
    )

    assert result == []


def test_get_job_action_queue_excludes_applied_job_even_when_urgent(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import get_job_action_queue

    db_path = tmp_path / "jobs.db"

    connection = sqlite3.connect(db_path)
    connection.execute(
        """
        CREATE TABLE jobs (
            JobID INTEGER PRIMARY KEY,
            Position TEXT NOT NULL,
            CompanyName TEXT NOT NULL,
            Deadline DATE,
            JobURL TEXT,
            Applied INTEGER DEFAULT 0,
            Status TEXT DEFAULT 'Vurderes',
            Notes TEXT,
            Priority TEXT
        )
        """
    )
    connection.execute(
        """
        INSERT INTO jobs (
            Position,
            CompanyName,
            Deadline,
            JobURL,
            Applied,
            Status,
            Priority
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "Systemforvalter",
            "Example AS",
            "2026-12-11",
            "https://example.com/jobs/applied",
            1,
            "Søkt",
            "Høy",
        ),
    )
    connection.commit()
    connection.close()

    result = get_job_action_queue(
        db_path=db_path,
        today=date(2026, 12, 11),
    )

    assert result == []


def test_get_job_action_queue_orders_by_nearest_deadline(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import get_job_action_queue

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.executemany(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    102,
                    "Jobb med senere frist",
                    "Example B AS",
                    "2026-12-10",
                    0,
                    "Vurderes",
                    "Høy",
                ),
                (
                    101,
                    "Jobb med nærmeste frist",
                    "Example A AS",
                    "2026-12-09",
                    0,
                    "Vurderes",
                    "Høy",
                ),
            ],
        )

    result = get_job_action_queue(
        db_path=db_path,
        today=date(2026, 12, 8),
    )

    assert [job["JobID"] for job in result] == [
        101,
        102,
    ]


def test_get_job_action_queue_includes_asap_job_without_deadline(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import get_job_action_queue

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                118,
                "Utvikler - agentisk KI og plattform",
                "Vygruppen",
                None,
                0,
                "Vurderes",
                "Søknadsfrist: Snarest.",
                "Høy",
            ),
        )

    result = get_job_action_queue(
        db_path=db_path,
        today=date(2026, 12, 8),
    )

    assert [job["JobID"] for job in result] == [118]


def test_get_job_action_queue_excludes_job_without_deadline_or_asap(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import get_job_action_queue

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                119,
                "Systemforvalter",
                "Example AS",
                None,
                0,
                "Vurderes",
                "Interessant kandidat.",
                "Høy",
            ),
        )

    result = get_job_action_queue(
        db_path=db_path,
        today=date(2026, 12, 8),
    )

    assert result == []


def test_get_job_action_queue_on_december_8_includes_december_10_deadline(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import get_job_action_queue

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                120,
                "Systemforvalter",
                "Example AS",
                "2026-12-10",
                0,
                "Vurderes",
                None,
                "Høy",
            ),
        )

    result = get_job_action_queue(
        db_path=db_path,
        today=date(2026, 12, 8),
    )

    assert [job["JobID"] for job in result] == [120]


def test_get_job_action_queue_on_december_10_includes_december_12_and_13_deadlines(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import get_job_action_queue

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.executemany(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    121,
                    "Systemforvalter",
                    "Example A AS",
                    "2026-12-12",
                    0,
                    "Vurderes",
                    None,
                    "Høy",
                ),
                (
                    122,
                    "IT-rådgiver",
                    "Example B AS",
                    "2026-12-13",
                    0,
                    "Vurderes",
                    None,
                    "Høy",
                ),
            ],
        )

    result = get_job_action_queue(
        db_path=db_path,
        today=date(2026, 12, 10),
    )

    assert [job["JobID"] for job in result] == [
        121,
        122,
    ]


@pytest.mark.parametrize(
    ("today", "deadline"),
    [
        ("2026-12-11", "2026-12-14"),  # Friday -> Monday
        ("2026-12-12", "2026-12-14"),  # Saturday -> Monday
        ("2026-12-13", "2026-12-14"),  # Sunday -> Monday
    ],
)
def test_get_job_action_queue_carries_weekend_through_monday(
    tmp_path,
    today,
    deadline,
):
    import sqlite3
    from datetime import date

    from src.job_agent import get_job_action_queue

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                123,
                "Systemforvalter",
                "Example AS",
                deadline,
                0,
                "Vurderes",
                None,
                "Høy",
            ),
        )

    result = get_job_action_queue(
        db_path=db_path,
        today=date.fromisoformat(today),
    )

    assert [job["JobID"] for job in result] == [123]


@pytest.mark.anyio
async def test_daily_job_workflow_expands_finn_result_page_requests(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow
    from src.web_search import WebSearchResult

    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    first_url = "https://www.finn.no/job/ad/9000000001"
    standard_url = "https://www.finn.no/job/ad/9000000002"

    result_page_request = {
        "query": "data engineer Oslo",
        "page_url": (
            "https://www.finn.no/job/"
            "search?q=data+engineer"
        ),
        "max_candidates": 10,
    }

    class FakeWebSearchService:
        def search(self, query, time_range=None):
            if query == "data engineer Oslo":
                return [
                    WebSearchResult(
                        title="Data Engineer",
                        url=result_page_request["page_url"],
                        content="FINN Jobb",
                    )
                ]
            return []

    read_urls = []

    async def fake_read_finn_result_page_candidates(
        *,
        query,
        page_url,
        page_reader,
        max_candidates=10,
    ):
        read_urls.append(page_url)
        if page_url != result_page_request["page_url"]:
            return []
        assert max_candidates == 10

        return [
            {
                "source": "finn_result_page",
                "query": query,
                "url": first_url,
            },
            {
                "source": "finn_result_page",
                "query": query,
                "url": standard_url,
            },
            {
                "source": "finn_result_page",
                "query": query,
                "url": "https://unknown-jobs.example/jobs/123",
            },
        ]

    evaluated_urls = []

    async def fake_evaluate_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        evaluated_urls.append(candidate["url"])

        return {
            "verified": False,
            "duplicate": False,
        }

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 12),
        db_path=db_path,
        search_service=FakeWebSearchService(),
        page_reader=object(),
        evaluate_candidate_func=fake_evaluate_candidate,
        persist_candidate_func=None,
        verify_action_queue_job_func=None,
        read_finn_result_page_candidates_func=(
            fake_read_finn_result_page_candidates
        ),
    )

    assert result_page_request["page_url"] in read_urls

    assert evaluated_urls == [
        first_url,
        standard_url,
    ]

    assert [
        candidate["url"]
        for candidate in result["new_candidates"]
    ] == [
        first_url,
        standard_url,
    ]


@pytest.mark.anyio
async def test_finn_result_page_candidate_loads_and_evaluates_ad(
    monkeypatch,
):
    from datetime import date

    import src.job_agent as job_agent
    from src.services import job_evaluation
    from src.services.ego_browser import EgoBrowserReadResult
    from src.web_search import WebSearchResult

    result_page_url = (
        "https://www.finn.no/job/search?q=python"
    )
    advertisement_url = (
        "https://www.finn.no/job/ad/123456789"
    )

    class FakeSearchService:
        def search(self, query, time_range=None):
            if "site:finn.no/job" in query:
                return [
                    WebSearchResult(
                        title="Python Developer stillinger",
                        url=result_page_url,
                        content="FINN Jobb",
                    )
                ]
            return []

    class FakePageReader:
        def __init__(self):
            self.urls = []

        async def read_page(self, url, **kwargs):
            self.urls.append(url)

            if url == result_page_url:
                return EgoBrowserReadResult(
                    task_space_id=1,
                    page="finn-search",
                    title="Python Developer | FINN Jobb",
                    url=result_page_url,
                    snapshot=(
                        '<a href="/job/ad/123456789">'
                        "Python Developer"
                        "</a>"
                    ),
                )

            if url == advertisement_url:
                return EgoBrowserReadResult(
                    task_space_id=1,
                    page="finn-ad",
                    title="Python Developer",
                    url=advertisement_url,
                    snapshot=(
                        "Stilling: Python Developer\n"
                        "Arbeidsgiver: Example AS\n"
                        "Sted: Drammen\n"
                        "Kvalifikasjoner:\n"
                        "- Kjennskap til Python\n"
                        "Arbeidsoppgaver:\n"
                        "- Opplæring og veiledning av brukere"
                    ),
                )

            if url == direct_finn_url:
                return EgoBrowserReadResult(
                    task_space_id=1,
                    page="finn-direct",
                    title="FINN Jobb",
                    url=direct_finn_url,
                    snapshot="",
                )

            raise AssertionError(f"Unexpected page URL: {url}")

    direct_finn_url = (
        "https://www.finn.no/job/search?q=python+Drammen"
    )
    profile = {
        "preferred_roles": ["python"],
        "preferred_locations": ["Drammen"],
        "verified_discovery_domains": [],
    }
    candidate_profile = {
        "skills": {
            "Python": {
                "status": "documented",
                "evidence": ["Technical skills: Python"],
            }
        }
    }
    page_reader = FakePageReader()

    monkeypatch.setattr(
        job_agent,
        "default_job_search_profile",
        lambda: profile,
    )
    monkeypatch.setattr(
        job_agent,
        "get_job_action_queue",
        lambda **kwargs: [],
    )
    monkeypatch.setattr(
        job_evaluation,
        "find_existing_job",
        lambda *args, **kwargs: None,
    )

    result = await job_agent.run_daily_job_workflow(
        today=date(2026, 12, 16),
        db_path=None,
        search_service=FakeSearchService(),
        page_reader=page_reader,
        candidate_profile=candidate_profile,
        persist_candidate_func=None,
        load_previous_jobs_func=lambda db_path: [],
    )

    assert page_reader.urls == [
        result_page_url,
        direct_finn_url,
        advertisement_url,
    ]
    assert len(result["evaluated_candidates"]) == 1

    evaluated = result["evaluated_candidates"][0]
    assert evaluated["candidate"] == {
        "source": "finn_result_page",
        "query": "python",
        "url": advertisement_url,
    }
    assert evaluated["evaluation"]["requirement_matches"] == [
        {
            "skill": "Python",
            "status": "matched",
            "required": True,
        }
    ]
    assert evaluated["evaluation"]["requirements_match"] == 15
    assert evaluated["evaluation"]["professional_match"] == 30
    assert evaluated["evaluation"]["technology_communication"] == 5
    assert evaluated["evaluation"]["known_weight"] == 50
    assert evaluated["evaluation"]["job_score"] == 100
    assert evaluated["evaluation"].get("verified") is True, (
        "Successful page validation should be reflected in the "
        f"evaluation: {evaluated['evaluation']!r}"
    )


@pytest.mark.anyio
async def test_workflow_only_persists_candidates_at_known_weight_threshold(
    monkeypatch,
):
    from datetime import date

    import src.job_agent as job_agent
    from src.services import job_evaluation

    job_url = "https://example.test/jobs/python-analyst"
    candidate = {
        "title": "Python Analyst",
        "url": job_url,
    }
    candidate_profile = {
        "skills": {
            "Python": {
                "status": "documented",
                "evidence": ["Technical skills: Python"],
            }
        }
    }
    persisted = []

    monkeypatch.setattr(
        job_evaluation,
        "find_existing_job",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        job_agent,
        "get_job_action_queue",
        lambda **kwargs: [],
    )

    async def run_with_commute_information(commute_minutes):
        job_ad = {
            "position": "Python Analyst",
            "company": "Example AS",
            "location": "Drammen",
            "url": job_url,
            "requirements": [
                {
                    "skill": "Python",
                    "required": True,
                }
            ],
            "communication": [
                "Opplæring og veiledning av brukere",
            ],
        }
        if commute_minutes is not None:
            job_ad["commute_minutes"] = commute_minutes

        async def evaluate_candidate(candidate, **kwargs):
            evaluation = job_evaluation.evaluate_job_ad(
                job_ad,
                db_path=None,
                candidate_profile=candidate_profile,
            )
            evaluation["verified"] = True
            evaluation["job_ad"] = job_ad
            return evaluation

        workflow_result = await job_agent.run_daily_job_workflow(
            today=date(2026, 12, 16),
            db_path=None,
            search_service=object(),
            page_reader=object(),
            candidate_profile=candidate_profile,
            discover_candidates_func=(
                lambda profile, **kwargs: [candidate]
            ),
            evaluate_candidate_func=evaluate_candidate,
            persist_candidate_func=lambda **job: persisted.append(job),
            load_previous_jobs_func=lambda db_path: [],
        )
        return workflow_result["evaluated_candidates"][0]["evaluation"]

    insufficient = await run_with_commute_information(None)
    assert insufficient["known_weight"] == 50
    assert insufficient["job_score"] == 100
    assert insufficient["recommendation"] is None
    assert persisted == []

    sufficient = await run_with_commute_information(45)
    assert sufficient["known_weight"] == 60
    assert sufficient["job_score"] == 100
    assert sufficient["recommendation"] == "VURDER"
    assert sufficient["recommendation_diagnostic"]["reason"] == "unresolved_eligibility"
    assert [job["job_url"] for job in persisted] == [job_url]


@pytest.mark.anyio
@pytest.mark.parametrize("reader_failure", ["runtime", "policy"])
async def test_daily_job_workflow_continues_when_finn_result_page_read_fails(
    tmp_path,
    reader_failure,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow
    from src.services.job_readonly_reader import JobPageReadError
    from src.web_search import WebSearchResult

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    direct_url = "https://www.finn.no/job/ad/9000000003"
    result_page_url = (
        "https://www.finn.no/job/"
        "search?q=data+engineer"
    )

    class FakeWebSearchService:
        def search(self, query, time_range=None):
            if query == "data engineer Oslo":
                return [
                    WebSearchResult(
                        title="Data Engineer",
                        url=result_page_url,
                        content="FINN Jobb",
                    )
                ]
            if query == "systemforvalter Oslo":
                return [
                    WebSearchResult(
                        title="Systemforvalter",
                        url=direct_url,
                        content="Systemforvalter i Oslo",
                    )
                ]
            return []

    read_urls = []

    async def failing_finn_reader(**kwargs):
        read_urls.append(kwargs["page_url"])
        error_type = RuntimeError if reader_failure == "runtime" else JobPageReadError
        raise error_type(
            "FINN result page unavailable"
        )

    evaluated_urls = []

    async def fake_evaluate_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        evaluated_urls.append(candidate["url"])

        return {
            "verified": False,
            "duplicate": False,
        }

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 12),
        db_path=db_path,
        search_service=FakeWebSearchService(),
        page_reader=object(),
        evaluate_candidate_func=fake_evaluate_candidate,
        persist_candidate_func=None,
        verify_action_queue_job_func=None,
        read_finn_result_page_candidates_func=(
            failing_finn_reader
        ),
    )

    assert result_page_url in read_urls
    assert all(
        url.startswith("https://www.finn.no/job/search?q=")
        for url in read_urls
    )

    assert [
        candidate["url"]
        for candidate in result["new_candidates"]
    ] == [
        direct_url,
    ]


@pytest.mark.anyio
async def test_daily_job_workflow_replaces_generic_vy_url_with_specific_ad(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    generic_url = (
        "https://www.vy.no/vygruppen/"
        "karriere-i-vy/ledige-stillinger"
    )
    specific_url = (
        "https://23151000.webcruiter.no/"
        "Main/recruit/public/5219917508"
    )

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                JobURL,
                Applied,
                Status,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                118,
                "Utvikler - agentisk KI og plattform",
                "Vygruppen",
                generic_url,
                0,
                "Vurderes",
                "Søknadsfrist: snarest",
                "Høy",
            ),
        )

    async def fake_verify_action_queue_job(
        job,
        page_reader,
    ):
        return {
            "verified": True,
            "active": True,
        }

    def fake_find_job_advertisement(
        position,
        company,
        search_service,
    ):
        assert position == (
            "Utvikler - agentisk KI og plattform"
        )
        assert company == "Vygruppen"

        return {
            "preferred": {
                "title": (
                    "Utvikler - agentisk KI og plattform"
                ),
                "url": specific_url,
                "content": "Vygruppen",
            },
            "alternatives": [],
        }

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 12),
        db_path=db_path,
        search_service=object(),
        page_reader=object(),
        discover_candidates_func=(
            lambda *args, **kwargs: []
        ),
        verify_action_queue_job_func=(
            fake_verify_action_queue_job
        ),
        find_job_advertisement_func=(
            fake_find_job_advertisement
        ),
    )

    assert len(result["recommendations"]) == 1

    recommendation = result["recommendations"][0]

    assert recommendation["source"] == "action_queue"
    assert recommendation["job"]["JobID"] == 118
    assert recommendation["job"]["JobURL"] == specific_url


@pytest.mark.anyio
async def test_daily_job_workflow_keeps_direct_job_url_without_lookup(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"
    direct_url = "https://www.finn.no/job/ad/482308159"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                JobURL,
                Applied,
                Status,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                118,
                "Utvikler - agentisk KI og plattform",
                "Vygruppen",
                direct_url,
                0,
                "Vurderes",
                "Søknadsfrist: snarest",
                "Høy",
            ),
        )

    async def fake_verify_action_queue_job(
        job,
        page_reader,
    ):
        assert job["JobURL"] == direct_url

        return {
            "verified": True,
            "active": True,
        }

    def fail_if_advertisement_lookup_runs(
        position,
        company,
        search_service,
    ):
        raise AssertionError(
            "Advertisement lookup should not run "
            "for an existing direct job URL."
        )

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 12),
        db_path=db_path,
        search_service=object(),
        page_reader=object(),
        discover_candidates_func=lambda *args, **kwargs: [],
        verify_action_queue_job_func=(
            fake_verify_action_queue_job
        ),
        find_job_advertisement_func=(
            fail_if_advertisement_lookup_runs
        ),
    )

    assert len(result["recommendations"]) == 1
    assert (
        result["recommendations"][0]["job"]["JobURL"]
        == direct_url
    )


@pytest.mark.anyio
async def test_daily_job_workflow_keeps_generic_url_when_no_better_ad_is_found(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"
    generic_url = (
        "https://www.vy.no/vygruppen/"
        "karriere-i-vy/ledige-stillinger"
    )

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                JobURL,
                Applied,
                Status,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                118,
                "Utvikler - agentisk KI og plattform",
                "Vygruppen",
                generic_url,
                0,
                "Vurderes",
                "Søknadsfrist: snarest",
                "Høy",
            ),
        )

    async def fake_verify_action_queue_job(
        job,
        page_reader,
    ):
        assert job["JobURL"] == generic_url

        return {
            "verified": True,
            "active": True,
        }

    def fake_find_job_advertisement(
        position,
        company,
        search_service,
    ):
        return {
            "preferred": None,
            "alternatives": [],
        }

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 12),
        db_path=db_path,
        search_service=object(),
        page_reader=object(),
        discover_candidates_func=lambda *args, **kwargs: [],
        verify_action_queue_job_func=(
            fake_verify_action_queue_job
        ),
        find_job_advertisement_func=(
            fake_find_job_advertisement
        ),
    )

    assert len(result["recommendations"]) == 1
    assert (
        result["recommendations"][0]["job"]["JobURL"]
        == generic_url
    )


@pytest.fixture
def verified_example_employer(monkeypatch):
    import src.job_agent as job_agent

    original = job_agent.default_job_search_profile

    def profile(*args, **kwargs):
        return {
            **original(*args, **kwargs),
            "verified_discovery_domains": ["example.com"],
        }

    monkeypatch.setattr(job_agent, "default_job_search_profile", profile)


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_returns_action_queue_and_new_candidates(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                118,
                "Utvikler - agentisk KI og plattform",
                "Vygruppen",
                None,
                0,
                "Vurderes",
                "Søknadsfrist: Snarest.",
                "Høy",
            ),
        )

    action_queue = [
        {
            "JobID": 118,
            "Position": "Utvikler - agentisk KI og plattform",
            "CompanyName": "Vygruppen",
            "Deadline": None,
            "JobURL": None,
            "Applied": 0,
            "Status": "Vurderes",
            "Notes": "Søknadsfrist: Snarest.",
            "Priority": "Høy",
        }
    ]

    new_candidates = [
        {
            "title": "Systemforvalter",
            "url": "https://example.com/jobs/systemforvalter",
            "query": "systemforvalter Drammen",
        }
    ]

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return new_candidates

    async def fake_evaluate_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        return {
            "recommendation": "VURDER",
        }

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 8),
        db_path=db_path,
        search_service=object(),
        page_reader=object(),
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=fake_evaluate_candidate,
        persist_candidate_func=None,
        verify_action_queue_job_func=None,
    )

    assert result == {
        "action_queue": action_queue,
        "new_candidates": new_candidates,
        "evaluated_candidates": [
            {
                "candidate": new_candidates[0],
                "evaluation": {
                    "recommendation": "VURDER",
                },
            }
        ],
        "discovery_diagnostics": {
            "arbeidsplassen": {
                "before_database_filter": 0,
                "database_duplicates": 0,
                "returned": 0,
            },
            "web": {"returned": 1},
            "combined": {"url_duplicates": 0, "accepted": 1},
        },
        "recommendations": [
            {
                "source": "action_queue",
                "action": "SØK I DAG",
                "reason": "Jobben har høy prioritet.",
                "urgency": "HASTER",
                "job": action_queue[0],
            }
        ],
        "republication_matches": [],
        "duplicate_count": 0,
        "created_count": 0,
        "registration_proposals": [],
        "further_evaluation": [],
        "discovery_errors": [],
    }

    assert result["created_count"] == 0

def test_daily_job_workflow_uses_action_queue_verifier_by_default():
    import inspect

    from src.job_agent import (
        run_daily_job_workflow,
        verify_action_queue_job,
    )

    signature = inspect.signature(
        run_daily_job_workflow
    )

    default = signature.parameters[
        "verify_action_queue_job_func"
    ].default

    assert default is verify_action_queue_job


@pytest.mark.anyio
async def test_daily_job_workflow_excludes_inactive_action_queue_job(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                CategoryName TEXT,
                Location TEXT,
                DateFound DATE,
                Deadline DATE,
                JobURL TEXT,
                MatchScore INTEGER,
                EnergyMatch TEXT,
                ASDMatch TEXT,
                Hybrid TEXT,
                PublicTransport TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE,
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                Position,
                CompanyName,
                DateFound,
                Deadline,
                JobURL,
                Applied,
                Status,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "IT-konsulent / IT-support",
                "SiMi Consulting AS",
                "2026-10-23",
                None,
                "https://www.finn.no/job/ad/479059307",
                0,
                "Vurderes",
                "Søknadsfrist snarest.",
                "Vurder denne uken",
            ),
        )

        connection.commit()

    async def fake_verify_action_queue_job(
        job,
        page_reader,
    ):
        assert job["CompanyName"] == "SiMi Consulting AS"
        assert job["Deadline"] is None
        assert (
            job["JobURL"]
            == "https://www.finn.no/job/ad/479059307"
        )

        return {
            "verified": False,
            "active": False,
        }

    result = await run_daily_job_workflow(
        today=date(2026, 12, 11),
        db_path=db_path,
        search_service=object(),
        page_reader=object(),
        discover_candidates_func=lambda *args, **kwargs: [],
        verify_action_queue_job_func=(
            fake_verify_action_queue_job
        ),
    )

    assert len(result["action_queue"]) == 1

    assert not any(
        recommendation.get("source") == "action_queue"
        and recommendation["job"]["CompanyName"]
        == "SiMi Consulting AS"
        for recommendation in result["recommendations"]
    )

    with sqlite3.connect(db_path) as connection:
        assert connection.execute(
            "SELECT Applied, Status FROM jobs"
        ).fetchone() == (0, "Vurderes")


@pytest.mark.anyio
async def test_daily_job_workflow_continues_after_ego_bridge_verification_failure(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow
    from src.services.ego_browser import (
        EgoBrowserReadResult,
        EgoBrowserResponseError,
    )

    db_path = tmp_path / "jobs.db"
    failed_url = "https://www.finn.no/job/ad/479059301"
    successful_url = "https://www.finn.no/job/ad/479059302"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )
        connection.executemany(
            """
            INSERT INTO jobs (
                Position,
                CompanyName,
                Deadline,
                JobURL,
                Applied,
                Status,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, 0, 'Vurderes', ?, 'Høy')
            """,
            [
                (
                    "Systemforvalter",
                    "Example One AS",
                    None,
                    failed_url,
                    "Søknadsfrist snarest.",
                ),
                (
                    "Data Engineer",
                    "Example Two AS",
                    None,
                    successful_url,
                    "Søknadsfrist snarest.",
                ),
            ],
        )

    class FakePageReader:
        def __init__(self):
            self.urls = []

        async def read_page(self, url):
            self.urls.append(url)
            if url == failed_url:
                raise EgoBrowserResponseError(
                    "Ego Bridge returned HTTP 500"
                )

            return EgoBrowserReadResult(
                task_space_id=1,
                page="job-page",
                url=url,
                title="Data Engineer",
                snapshot=(
                    "Stilling: Data Engineer\n"
                    "Arbeidsgiver: Example Two AS"
                ),
            )

    page_reader = FakePageReader()
    result = await run_daily_job_workflow(
        today=date(2026, 12, 16),
        db_path=db_path,
        search_service=object(),
        page_reader=page_reader,
        discover_candidates_func=lambda *args, **kwargs: [],
        load_previous_jobs_func=lambda db_path: [],
    )

    assert page_reader.urls == [failed_url, successful_url]
    assert {
        job["JobURL"]: job["Status"]
        for job in result["action_queue"]
    }[failed_url] == "Vurderes"
    assert [
        recommendation["job"]["JobURL"]
        for recommendation in result["recommendations"]
        if recommendation["source"] == "action_queue"
    ] == [successful_url]

    with sqlite3.connect(db_path) as connection:
        failed_status = connection.execute(
            "SELECT Status FROM jobs WHERE JobURL = ?",
            (failed_url,),
        ).fetchone()[0]

    assert failed_status == "Vurderes"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("verification", "recommended"),
    [
        ({"verified": True, "active": True}, True),
        ({"verified": True}, True),
        ({"verified": True, "active": False}, False),
        ({"verified": False, "active": True}, False),
        ({}, False),
    ],
)
async def test_daily_job_workflow_filters_action_queue_verification(
    monkeypatch, tmp_path, verification, recommended,
):
    from datetime import date

    import src.job_agent as module

    job = {
        "Position": "Systemforvalter",
        "CompanyName": "Example AS",
        "Deadline": None,
    }
    queue = [job]
    page_reader = object()

    monkeypatch.setattr(
        module, "get_job_action_queue", lambda **kwargs: queue,
    )

    async def verify_job(actual_job, actual_page_reader):
        assert actual_job is job
        assert actual_page_reader is page_reader
        return verification

    result = await module.run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 11),
        db_path=tmp_path / "jobs.db",
        search_service=object(),
        page_reader=page_reader,
        discover_candidates_func=lambda *args, **kwargs: [],
        verify_action_queue_job_func=verify_job,
    )

    assert result["action_queue"] == queue
    assert bool(result["recommendations"]) is recommended


@pytest.mark.anyio
async def test_daily_job_workflow_loads_action_queue_from_database(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                118,
                "Utvikler - agentisk KI og plattform",
                "Vygruppen",
                None,
                0,
                "Vurderes",
                "Søknadsfrist: Snarest.",
                "Høy",
            ),
        )

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return []

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 8),
        db_path=db_path,
        search_service=object(),
        page_reader=object(),
        search_jobs_func=fake_search_jobs,
    )

    assert [
        job["JobID"]
        for job in result["action_queue"]
    ] == [118]

    assert result["new_candidates"] == []


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_searches_for_new_candidates(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    expected_candidates = [
        {
            "title": "Systemforvalter",
            "url": "https://example.com/jobs/systemforvalter",
            "query": "systemforvalter Drammen",
        }
    ]

    class FakeSearchService:
        pass

    search_service = FakeSearchService()

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return expected_candidates

    async def fake_evaluate_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        return {}

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 8),
        db_path=db_path,
        search_service=search_service,
        page_reader=object(),
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=fake_evaluate_candidate,
        persist_candidate_func=None,
    )

    assert result["action_queue"] == []
    assert result["new_candidates"] == expected_candidates


@pytest.mark.anyio
async def test_daily_job_workflow_uses_default_search_profile(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    observed = {}

    class FakeSearchService:
        pass

    search_service = FakeSearchService()

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        observed["profile"] = profile
        return []

    await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 8),
        db_path=db_path,
        search_service=search_service,
        page_reader=object(),
        search_jobs_func=fake_search_jobs,
    )

    profile = observed["profile"]

    assert profile["preferred_locations"] == [
        "Drammen",
        "Asker",
        "Oslo",
    ]

    assert profile["max_commute_minutes"] == 65

    assert "systemforvalter" in profile["preferred_roles"]
    assert "applikasjonsforvalter" in profile["preferred_roles"]


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_reads_new_candidate_pages(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    candidates = [
        {
            "title": "Systemforvalter",
            "url": "https://example.com/jobs/systemforvalter",
            "query": "systemforvalter Drammen",
        }
    ]

    class FakeSearchService:
        pass

    class FakePage:
        title = "Systemforvalter"
        url = "https://example.com/jobs/systemforvalter"
        snapshot = "Stillingsannonse for systemforvalter."

    class FakePageReader:
        def __init__(self):
            self.urls = []

        async def read_page(self, url):
            self.urls.append(url)
            return FakePage()

    page_reader = FakePageReader()

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return candidates

    async def fake_evaluate_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        await page_reader.read_page(candidate["url"])
        return {}

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 8),
        db_path=db_path,
        search_service=FakeSearchService(),
        page_reader=page_reader,
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=fake_evaluate_candidate,
        persist_candidate_func=None,
    )

    assert page_reader.urls == [
        "https://example.com/jobs/systemforvalter"
    ]

    assert len(result["new_candidates"]) == 1


@pytest.mark.anyio
async def test_daily_job_workflow_routes_candidates_by_source(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    arbeidsplassen_candidate = {
        "source": "arbeidsplassen",
        "title": "Systemforvalter",
        "url": (
            "https://example.test/"
            "api/v1/feedentry/entry-123"
        ),
        "content": "Arbeidsplassen candidate",
    }

    web_candidate = {
        "source": "web",
        "title": "Applikasjonsforvalter",
        "url": "https://www.finn.no/job/ad/123",
        "content": "Web candidate",
    }

    observed = {
        "arbeidsplassen": [],
        "web": [],
    }

    def fake_discover_job_candidates(
        profile,
        *,
        search_service,
        arbeidsplassen_provider,
        db_path,
        diagnostics=None,
    ):
        return [
            arbeidsplassen_candidate,
            web_candidate,
        ]

    async def fake_evaluate_arbeidsplassen_candidate(
        candidate,
        *,
        arbeidsplassen_provider,
        db_path,
        candidate_profile,
    ):
        observed["arbeidsplassen"].append(candidate)

        return {
            "verified": False,
            "continue_evaluation": False,
            "recommendation": None,
        }

    async def fake_evaluate_web_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        observed["web"].append(candidate)

        return {
            "verified": False,
            "continue_evaluation": False,
            "recommendation": None,
        }

    await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 9),
        db_path=db_path,
        search_service=object(),
        page_reader=object(),
        arbeidsplassen_provider=object(),
        discover_candidates_func=(
            fake_discover_job_candidates
        ),
        evaluate_candidate_func=(
            fake_evaluate_web_candidate
        ),
        evaluate_arbeidsplassen_candidate_func=(
            fake_evaluate_arbeidsplassen_candidate
        ),
        persist_candidate_func=None,
    )

    assert observed == {
        "arbeidsplassen": [
            arbeidsplassen_candidate,
        ],
        "web": [
            web_candidate,
        ],
    }


@pytest.mark.anyio
async def test_daily_job_workflow_uses_combined_discovery(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    arbeidsplassen_candidate = {
        "title": "Systemforvalter",
        "url": (
            "https://example.test/"
            "api/v1/feedentry/entry-123"
        ),
        "content": "Arbeidsplassen candidate",
    }

    observed = {}

    def fake_discover_job_candidates(
        profile,
        *,
        search_service,
        arbeidsplassen_provider,
        db_path,
        diagnostics=None,
    ):
        observed["profile"] = profile
        observed["search_service"] = search_service
        observed["arbeidsplassen_provider"] = (
            arbeidsplassen_provider
        )
        observed["db_path"] = db_path

        return [
            arbeidsplassen_candidate
        ]

    async def fake_evaluate_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        return {
            "verified": False,
            "continue_evaluation": False,
            "recommendation": None,
        }

    search_service = object()
    arbeidsplassen_provider = object()

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 9),
        db_path=db_path,
        search_service=search_service,
        page_reader=object(),
        arbeidsplassen_provider=(
            arbeidsplassen_provider
        ),
        discover_candidates_func=(
            fake_discover_job_candidates
        ),
        evaluate_candidate_func=(
            fake_evaluate_candidate
        ),
        persist_candidate_func=None,
    )

    assert observed["search_service"] is search_service
    assert (
        observed["arbeidsplassen_provider"]
        is arbeidsplassen_provider
    )
    assert observed["db_path"] == db_path

    assert result["new_candidates"] == [
        arbeidsplassen_candidate
    ]


@pytest.mark.anyio
async def test_daily_job_workflow_returns_discovery_diagnostics(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    expected_diagnostics = {
        "arbeidsplassen": {
            "items": 4,
            "active": 3,
            "inactive": 1,
            "role_rejected": 1,
            "location_rejected": 1,
            "before_database_filter": 1,
            "database_duplicates": 0,
            "returned": 1,
        },
        "web": {
            "returned": 0,
        },
        "combined": {
            "url_duplicates": 0,
            "accepted": 1,
        },
    }
    discovery_calls = []

    def fake_discover_candidates(
        profile,
        *,
        search_service,
        arbeidsplassen_provider,
        db_path,
        diagnostics=None,
    ):
        discovery_calls.append(diagnostics)
        diagnostics.update(expected_diagnostics)
        return []

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 10),
        db_path=db_path,
        search_service=object(),
        page_reader=object(),
        discover_candidates_func=fake_discover_candidates,
        persist_candidate_func=None,
    )

    assert result["discovery_diagnostics"] == (
        expected_diagnostics
    )
    assert len(discovery_calls) == 1
    assert result["discovery_diagnostics"] is discovery_calls[0]


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_evaluates_new_candidates(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    candidates = [
        {
            "title": "Systemforvalter",
            "url": "https://example.com/jobs/systemforvalter",
            "query": "systemforvalter Drammen",
        }
    ]

    candidate_profile = {
        "skills": {
            "systemforvaltning": {
                "status": "documented",
                "evidence": ["Relevant erfaring"],
                "evidence_types": ["competence"],
            }
        }
    }

    class FakeSearchService:
        pass

    class FakePage:
        title = "Systemforvalter"
        url = "https://example.com/jobs/systemforvalter"
        snapshot = "Stillingsannonse"

    class FakePageReader:
        async def read_page(self, url):
            return FakePage()

    observed = {}

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return candidates

    async def fake_evaluate_job_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        observed["candidate"] = candidate
        observed["candidate_profile"] = candidate_profile

        return {
            "duplicate": False,
            "job_score": 85,
            "recommendation": "SØK",
        }

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 8),
        db_path=db_path,
        search_service=FakeSearchService(),
        page_reader=FakePageReader(),
        search_jobs_func=fake_search_jobs,
        candidate_profile=candidate_profile,
        evaluate_candidate_func=fake_evaluate_job_candidate,
        persist_candidate_func=None,
    )

    assert observed["candidate"] == candidates[0]
    assert observed["candidate_profile"] == candidate_profile

    assert result["evaluated_candidates"] == [
        {
            "candidate": candidates[0],
            "evaluation": {
                "duplicate": False,
                "job_score": 85,
                "recommendation": "SØK",
            },
        }
    ]


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_returns_prioritized_verified_recommendations(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    candidates = [
        {
            "title": "IT-rådgiver",
            "url": "https://example.com/jobs/it-radgiver",
            "query": "IT-rådgiver Drammen",
        },
        {
            "title": "Systemforvalter",
            "url": "https://example.com/jobs/systemforvalter",
            "query": "systemforvalter Drammen",
        },
        {
            "title": "Power BI-konsulent",
            "url": "https://example.com/jobs/power-bi",
            "query": "Power BI Oslo",
        },
    ]

    evaluations = {
        candidates[0]["url"]: {
            "verified": True,
            "duplicate": False,
            "job_score": 78,
            "recommendation": "VURDER",
        },
        candidates[1]["url"]: {
            "verified": True,
            "duplicate": False,
            "job_score": 92,
            "recommendation": "SØK",
        },
        candidates[2]["url"]: {
            "verified": False,
            "duplicate": False,
            "job_score": 99,
            "recommendation": "SØK",
        },
    }

    class FakeSearchService:
        pass

    class FakePageReader:
        pass

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return candidates

    async def fake_evaluate_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        return evaluations[candidate["url"]]

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 9),
        db_path=db_path,
        search_service=FakeSearchService(),
        page_reader=FakePageReader(),
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=fake_evaluate_candidate,
        persist_candidate_func=None,
    )

    assert result["recommendations"] == [
        {
            "source": "new_candidate",
            "action": "SØK",
            "reason": "Jobbscore 92 gir anbefalingen SØK.",
            "candidate": candidates[1],
            "evaluation": evaluations[candidates[1]["url"]],
        },
        {
            "source": "new_candidate",
            "action": "VURDER",
            "reason": "Jobbscore 78 gir anbefalingen VURDER.",
            "candidate": candidates[0],
            "evaluation": evaluations[candidates[0]["url"]],
        },
    ]


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_prioritizes_urgent_action_queue_job(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                JobURL,
                Applied,
                Status,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                118,
                "Utvikler - agentisk KI og plattform",
                "Vygruppen",
                "2026-12-10",
                "https://example.com/jobs/118",
                0,
                "Vurderes",
                "Høy",
            ),
        )

    candidate = {
        "title": "Systemforvalter",
        "url": "https://example.com/jobs/systemforvalter",
        "query": "systemforvalter Drammen",
    }

    class FakeSearchService:
        pass

    class FakePageReader:
        pass

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return [candidate]

    async def fake_evaluate_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        return {
            "verified": True,
            "duplicate": False,
            "job_score": 92,
            "recommendation": "SØK",
        }

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 9),
        db_path=db_path,
        search_service=FakeSearchService(),
        page_reader=FakePageReader(),
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=fake_evaluate_candidate,
        persist_candidate_func=None,
        verify_action_queue_job_func=None,
    )

    assert result["recommendations"][0] == {
        "source": "action_queue",
        "action": "SØK I DAG",
        "reason": "Søknadsfristen er 2026-12-10.",
        "urgency": "HASTER",
        "job": result["action_queue"][0],
    }

    assert result["recommendations"][1] == {
        "source": "new_candidate",
        "action": "SØK",
        "reason": "Jobbscore 92 gir anbefalingen SØK.",
        "candidate": candidate,
        "evaluation": {
            "verified": True,
            "duplicate": False,
            "job_score": 92,
            "recommendation": "SØK",
        },
    }


@pytest.mark.anyio
async def test_daily_job_workflow_marks_action_queue_job_apply_today(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                118,
                "Systemforvalter",
                "Example AS",
                "2026-12-10",
                0,
                "Vurderes",
                "Høy",
            ),
        )

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 9),
        db_path=db_path,
        search_service=object(),
        page_reader=object(),
        search_jobs_func=lambda *args, **kwargs: [],
        persist_candidate_func=None,
        verify_action_queue_job_func=None,
    )

    assert result["recommendations"][0]["action"] == "SØK I DAG"


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_marks_new_candidate_as_consider(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    candidate = {
        "title": "Systemforvalter",
        "url": "https://example.com/jobs/systemforvalter",
        "query": "systemforvalter Drammen",
    }

    class FakeSearchService:
        pass

    class FakePageReader:
        pass

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return [candidate]

    async def fake_evaluate_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        return {
            "verified": True,
            "duplicate": False,
            "job_score": 78,
            "recommendation": "VURDER",
        }

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 9),
        db_path=db_path,
        search_service=FakeSearchService(),
        page_reader=FakePageReader(),
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=fake_evaluate_candidate,
        persist_candidate_func=None,
    )

    assert result["recommendations"][0]["action"] == "VURDER"


@pytest.mark.anyio
async def test_daily_job_workflow_explains_action_queue_deadline_priority(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                118,
                "Systemforvalter",
                "Example AS",
                "2026-12-10",
                0,
                "Vurderes",
                "Høy",
            ),
        )

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 9),
        db_path=db_path,
        search_service=object(),
        page_reader=object(),
        search_jobs_func=lambda *args, **kwargs: [],
        persist_candidate_func=None,
        verify_action_queue_job_func=None,
    )

    recommendation = result["recommendations"][0]

    assert recommendation["source"] == "action_queue"
    assert recommendation["action"] == "SØK I DAG"
    assert recommendation["reason"] == (
        "Søknadsfristen er 2026-12-10."
    )


@pytest.mark.anyio
async def test_daily_job_workflow_marks_next_day_deadline_as_urgent(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                118,
                "Systemforvalter",
                "Example AS",
                "2026-12-10",
                0,
                "Vurderes",
                "Høy",
            ),
        )

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 9),
        db_path=db_path,
        search_service=object(),
        page_reader=object(),
        search_jobs_func=lambda *args, **kwargs: [],
        persist_candidate_func=None,
        verify_action_queue_job_func=None,
    )

    recommendation = result["recommendations"][0]

    assert recommendation["source"] == "action_queue"
    assert recommendation["action"] == "SØK I DAG"
    assert recommendation["urgency"] == "HASTER"


@pytest.mark.anyio
async def test_daily_job_workflow_plans_action_queue_job_due_in_two_days(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Deadline,
                Applied,
                Status,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                118,
                "Systemforvalter",
                "Example AS",
                "2026-12-11",
                0,
                "Vurderes",
                "Høy",
            ),
        )

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 9),
        db_path=db_path,
        search_service=object(),
        page_reader=object(),
        search_jobs_func=lambda *args, **kwargs: [],
        persist_candidate_func=None,
        verify_action_queue_job_func=None,
    )

    recommendation = result["recommendations"][0]

    assert recommendation["source"] == "action_queue"
    assert recommendation["urgency"] == "PLANLEGG"
    assert recommendation["action"] == "PLANLEGG"


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_explains_new_candidate_job_score(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    candidate = {
        "title": "Systemforvalter",
        "url": "https://example.com/jobs/systemforvalter",
        "query": "systemforvalter Drammen",
    }

    class FakeSearchService:
        pass

    class FakePageReader:
        pass

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return [candidate]

    async def fake_evaluate_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        return {
            "verified": True,
            "duplicate": False,
            "job_score": 92,
            "recommendation": "SØK",
        }

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 9),
        db_path=db_path,
        search_service=FakeSearchService(),
        page_reader=FakePageReader(),
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=fake_evaluate_candidate,
        persist_candidate_func=None,
    )

    recommendation = result["recommendations"][0]

    assert recommendation["source"] == "new_candidate"
    assert recommendation["action"] == "SØK"
    assert recommendation["reason"] == (
        "Jobbscore 92 gir anbefalingen SØK."
    )


def test_format_daily_job_recommendations_formats_action_queue_job():
    from src.job_agent import format_daily_job_recommendations

    recommendations = [
        {
            "source": "action_queue",
            "action": "SØK I DAG",
            "reason": "Søknadsfristen er 2026-12-10.",
            "urgency": "HASTER",
            "job": {
                "JobID": 118,
                "Position": "Systemforvalter",
                "CompanyName": "Example AS",
                "Deadline": "2026-12-10",
                "JobURL": "https://example.com/jobs/systemforvalter",
            },
        }
    ]

    result = format_daily_job_recommendations(
        recommendations
    )

    assert result == (
        "SØK I DAG\n"
        "Systemforvalter – Example AS\n"
        "JobID: 118\n"
        "HASTER\n"
        "Søknadsfristen er 2026-12-10.\n"
        "ANNONSE:\n"
        "https://example.com/jobs/systemforvalter"
    )


def test_format_daily_job_recommendations_formats_new_candidate():
    from src.job_agent import format_daily_job_recommendations

    recommendations = [
        {
            "source": "new_candidate",
            "action": "VURDER",
            "reason": (
                "Jobbscore 78 gir anbefalingen VURDER."
            ),
            "candidate": {
                "title": "Systemforvalter",
                "url": (
                    "https://example.com/jobs/"
                    "systemforvalter"
                ),
                "query": "systemforvalter Drammen",
            },
            "evaluation": {
                "verified": True,
                "duplicate": False,
                "job_score": 78,
                "recommendation": "VURDER",
            },
        }
    ]

    result = format_daily_job_recommendations(
        recommendations
    )

    assert result == (
        "VURDER\n"
        "Systemforvalter\n"
        "Jobbscore 78 gir anbefalingen VURDER.\n"
        "ANNONSE:\n"
        "https://example.com/jobs/systemforvalter"
    )


def test_format_daily_job_recommendations_formats_multiple_recommendations():
    from src.job_agent import format_daily_job_recommendations

    recommendations = [
        {
            "source": "action_queue",
            "action": "SØK I DAG",
            "reason": "Søknadsfristen er 2026-12-10.",
            "urgency": "HASTER",
            "job": {
                "JobID": 118,
                "Position": "Systemforvalter",
                "CompanyName": "Example AS",
                "Deadline": "2026-12-10",
            },
        },
        {
            "source": "new_candidate",
            "action": "VURDER",
            "reason": (
                "Jobbscore 78 gir anbefalingen VURDER."
            ),
            "candidate": {
                "title": "Digitaliseringsrådgiver",
                "url": "https://example.com/jobs/digitalisering",
                "query": "digitaliseringsrådgiver Drammen",
            },
            "evaluation": {
                "verified": True,
                "duplicate": False,
                "job_score": 78,
                "recommendation": "VURDER",
            },
        },
    ]

    result = format_daily_job_recommendations(
        recommendations
    )

    assert result == (
        "SØK I DAG\n"
        "Systemforvalter – Example AS\n"
        "JobID: 118\n"
        "HASTER\n"
        "Søknadsfristen er 2026-12-10.\n"
        "\n"
        "VURDER\n"
        "Digitaliseringsrådgiver\n"
        "Jobbscore 78 gir anbefalingen VURDER.\n"
        "ANNONSE:\n"
        "https://example.com/jobs/digitalisering"
    )


@pytest.mark.parametrize(
    ("job_urls", "expected_url"),
    [
        ({"url": "https://example.com/fallback"}, "https://example.com/fallback"),
        (
            {"JobURL": "https://example.com/job", "url": "https://example.com/fallback"},
            "https://example.com/job",
        ),
        ({"JobURL": "", "url": ""}, None),
    ],
)
def test_format_daily_job_recommendations_job_url_fallback(job_urls, expected_url):
    from src.job_agent import format_daily_job_recommendations

    job = {"Position": "Systemforvalter", "CompanyName": "Example AS", **job_urls}
    result = format_daily_job_recommendations(
        [{
            "source": "action_queue",
            "action": "SØK I DAG",
            "reason": "Søk nå.",
            "urgency": "HASTER",
            "job": job,
        }]
    )

    expected = "SØK I DAG\nSystemforvalter – Example AS\nHASTER\nSøk nå."
    if expected_url:
        expected += f"\nANNONSE:\n{expected_url}"
    assert result == expected


def test_format_daily_job_recommendations_candidate_without_url():
    from src.job_agent import format_daily_job_recommendations

    result = format_daily_job_recommendations(
        [{
            "source": "new_candidate",
            "action": "VURDER",
            "reason": "Vurder stillingen.",
            "candidate": {"title": "Systemforvalter"},
        }]
    )

    assert result == "VURDER\nSystemforvalter\nVurder stillingen."


def test_format_daily_job_recommendations_handles_empty_list():
    from src.job_agent import format_daily_job_recommendations

    result = format_daily_job_recommendations([])

    assert result == "Ingen jobber å prioritere i dag."


def test_daily_report_includes_usn_republication():
    from src.job_agent import format_daily_job_recommendations

    republication_matches = [
        {
            "previous_job_id": 66,
            "score": 85,
            "requires_confirmation": True,
            "candidate": {
                "url": "https://example.com/new-usn-66",
            },
            "job_ad": {
                "position": "Funksjonell rådgiver",
                "company": "Universitetet i Sørøst-Norge",
            },
        }
    ]

    report = format_daily_job_recommendations(
        recommendations=[],
        republication_matches=republication_matches,
    )

    assert "MULIG NYUTLYSNING" in report
    assert "Funksjonell rådgiver" in report
    assert "Universitetet i Sørøst-Norge" in report
    assert "JobID: 66" in report
    assert "https://example.com/new-usn-66" in report
    assert "Krever manuell gjennomgang" in report
    assert "Ingen jobber å prioritere i dag." not in report


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_does_not_persist_duplicate_candidate(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    candidate = {
        "title": "Systemforvalter",
        "url": "https://example.com/jobs/systemforvalter",
        "query": "systemforvalter Drammen",
    }

    class FakeSearchService:
        pass

    class FakePageReader:
        pass

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return [candidate]

    async def fake_evaluate_job_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        return {
            "duplicate": True,
            "existing_job": {
                "JobID": 42,
                "Status": "Søkt",
                "Applied": 1,
            },
            "continue_evaluation": False,
        }

    persisted = []

    def fake_persist_candidate(
        *,
        db_path,
        position,
        company_name,
        location=None,
        deadline=None,
        job_url=None,
    ):
        persisted.append(
            {
                "db_path": db_path,
                "position": position,
                "company_name": company_name,
                "location": location,
                "deadline": deadline,
                "job_url": job_url,
            }
        )

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 8),
        db_path=db_path,
        search_service=FakeSearchService(),
        page_reader=FakePageReader(),
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=fake_evaluate_job_candidate,
        persist_candidate_func=fake_persist_candidate,
    )

    assert persisted == []
    assert result["duplicate_count"] == 1
    assert result["created_count"] == 0


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_does_not_persist_unverified_candidate(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    candidate = {
        "title": "Systemforvalter",
        "url": "https://example.com/jobs/systemforvalter",
        "query": "systemforvalter Drammen",
    }

    class FakeSearchService:
        pass

    class FakePageReader:
        pass

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return [candidate]

    async def fake_evaluate_job_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        return {
            "verified": False,
            "continue_evaluation": False,
            "recommendation": None,
        }

    persisted = []

    def fake_persist_candidate(
        *,
        db_path,
        position,
        company_name,
        location=None,
        deadline=None,
        job_url=None,
    ):
        persisted.append(
            {
                "position": position,
                "company_name": company_name,
            }
        )

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 9),
        db_path=db_path,
        search_service=FakeSearchService(),
        page_reader=FakePageReader(),
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=fake_evaluate_job_candidate,
        persist_candidate_func=fake_persist_candidate,
    )

    assert persisted == []
    assert result["created_count"] == 0
    assert result["evaluated_candidates"] == [
        {
            "candidate": candidate,
            "evaluation": {
                "verified": False,
                "continue_evaluation": False,
                "recommendation": None,
            },
        }
    ]


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_persists_relevant_new_candidate(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    candidate = {
        "title": "Systemforvalter",
        "url": "https://example.com/jobs/systemforvalter",
        "query": "systemforvalter Drammen",
    }

    evaluation = {
        "duplicate": False,
        "continue_evaluation": True,
        "job_score": 85,
        "recommendation": "SØK",
        "job_ad": {
            "position": "Systemforvalter",
            "company": "Example AS",
            "location": "Drammen",
            "deadline": date(2026, 12, 10),
            "url": "https://example.com/jobs/systemforvalter",
        },
    }

    class FakeSearchService:
        pass

    class FakePageReader:
        pass

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return [candidate]

    async def fake_evaluate_job_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        return evaluation

    persisted = []

    def fake_persist_candidate(
        *,
        db_path,
        position,
        company_name,
        location=None,
        deadline=None,
        job_url=None,
    ):
        persisted.append(
            {
                "db_path": db_path,
                "position": position,
                "company_name": company_name,
                "location": location,
                "deadline": deadline,
                "job_url": job_url,
            }
        )

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 8),
        db_path=db_path,
        search_service=FakeSearchService(),
        page_reader=FakePageReader(),
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=fake_evaluate_job_candidate,
        persist_candidate_func=fake_persist_candidate,
    )

    assert persisted == [
        {
            "db_path": db_path,
            "position": "Systemforvalter",
            "company_name": "Example AS",
            "location": "Drammen",
            "deadline": date(2026, 12, 10),
            "job_url": candidate["url"],
        }
    ]

    assert result["duplicate_count"] == 0
    assert result["created_count"] == 1


@pytest.mark.anyio
async def test_daily_job_workflow_does_not_persist_rejected_candidate(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    candidate = {
        "title": "Senior Developer",
        "url": "https://example.com/jobs/senior-developer",
        "query": "developer Oslo",
    }

    class FakeSearchService:
        pass

    class FakePageReader:
        pass

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return [candidate]

    async def fake_evaluate_job_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        return {
            "duplicate": False,
            "continue_evaluation": True,
            "job_score": 35,
            "recommendation": "STYR UNNA",
        }

    persisted = []

    def fake_persist_candidate(
        *,
        db_path,
        position,
        company_name,
        location=None,
        deadline=None,
        job_url=None,
    ):
        persisted.append(
            {
                "db_path": db_path,
                "position": position,
                "company_name": company_name,
                "location": location,
                "deadline": deadline,
                "job_url": job_url,
            }
        )

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 8),
        db_path=db_path,
        search_service=FakeSearchService(),
        page_reader=FakePageReader(),
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=fake_evaluate_job_candidate,
        persist_candidate_func=fake_persist_candidate,
    )

    assert persisted == []
    assert result["created_count"] == 0


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_persists_candidate_to_review(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    candidate = {
        "title": "IT-rådgiver",
        "url": "https://example.com/jobs/it-radgiver",
        "query": "IT-rådgiver Oslo",
    }

    evaluation = {
        "duplicate": False,
        "continue_evaluation": True,
        "job_score": 70,
        "recommendation": "VURDER",
        "job_ad": {
            "position": "IT-rådgiver",
            "company": "Example AS",
            "location": "Oslo",
            "deadline": None,
            "url": "https://example.com/jobs/it-radgiver",
        },
    }

    class FakeSearchService:
        pass

    class FakePageReader:
        pass

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return [candidate]

    async def fake_evaluate_job_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        return evaluation

    persisted = []

    def fake_persist_candidate(
        *,
        db_path,
        position,
        company_name,
        location=None,
        deadline=None,
        job_url=None,
    ):
        persisted.append(
            {
                "db_path": db_path,
                "position": position,
                "company_name": company_name,
                "location": location,
                "deadline": deadline,
                "job_url": job_url,
            }
        )

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 8),
        db_path=db_path,
        search_service=FakeSearchService(),
        page_reader=FakePageReader(),
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=fake_evaluate_job_candidate,
        persist_candidate_func=fake_persist_candidate,
    )

    assert persisted == [
        {
            "db_path": db_path,
            "position": "IT-rådgiver",
            "company_name": "Example AS",
            "location": "Oslo",
            "deadline": None,
            "job_url": candidate["url"],
        }
    ]
    assert result["created_count"] == 1
    assert result["duplicate_count"] == 0


@pytest.mark.anyio
async def test_usn_66_end_to_end_read_only(tmp_path, monkeypatch):
    import hashlib
    import socket
    import sqlite3
    from contextlib import closing
    from datetime import date
    from pathlib import Path

    import src.job_agent as job_agent

    original_path = Path.home() / "jobs.db"
    if not original_path.is_file():
        pytest.skip("Local job database is not available")

    snapshot_path = tmp_path / "jobs.db"
    try:
        with closing(
            sqlite3.connect(
                f"{original_path.resolve().as_uri()}?mode=ro",
                uri=True,
            )
        ) as original, closing(sqlite3.connect(snapshot_path)) as snapshot:
            original.backup(snapshot)

        before_digest = hashlib.sha256(snapshot_path.read_bytes()).digest()

        def block_network(*args, **kwargs):
            raise AssertionError(
                "Network access attempted during isolated dry-run"
            )

        monkeypatch.setattr(socket, "create_connection", block_network)
        monkeypatch.setattr(socket.socket, "connect", block_network)

        with closing(
            sqlite3.connect(
                f"{snapshot_path.resolve().as_uri()}?mode=ro",
                uri=True,
            )
        ) as snapshot:
            before = snapshot.execute(
                "SELECT * FROM Jobs WHERE JobID = ?", (66,)
            ).fetchone()
        assert before is not None

        new_candidate = {
            "source": "web",
            "url": "https://example.com/new-usn-66",
        }

        def fake_discover(profile, **kwargs):
            return [new_candidate]

        async def fake_evaluate(candidate, **kwargs):
            return {
                "verified": True,
                "duplicate": False,
                "continue_evaluation": False,
                "job_ad": {
                    "position": "Funksjonell rådgiver",
                    "company": "Universitetet i Sørøst-Norge",
                    "location": "Vestfold / Drammen",
                    "url": candidate["url"],
                },
            }

        monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])
        result = await job_agent.run_daily_job_workflow(
            today=date(2026, 12, 10),
            db_path=snapshot_path,
            search_service=object(),
            page_reader=object(),
            discover_candidates_func=fake_discover,
            evaluate_candidate_func=fake_evaluate,
            persist_candidate_func=None,
            verify_action_queue_job_func=None,
            find_job_advertisement_func=None,
        )

        with closing(
            sqlite3.connect(
                f"{snapshot_path.resolve().as_uri()}?mode=ro",
                uri=True,
            )
        ) as snapshot:
            after = snapshot.execute(
                "SELECT * FROM Jobs WHERE JobID = ?", (66,)
            ).fetchone()

        assert after == before
        assert hashlib.sha256(snapshot_path.read_bytes()).digest() == before_digest
        matches = result["republication_matches"]
        assert len(matches) == 1
        assert matches[0]["previous_job_id"] == 66
        assert matches[0]["requires_confirmation"] is True
    finally:
        snapshot_path.unlink(missing_ok=True)


@pytest.mark.anyio
async def test_daily_workflow_loads_republication_history_automatically(
    tmp_path,
    monkeypatch,
):
    import sqlite3
    from contextlib import closing
    from datetime import date

    import src.job_agent as job_agent

    db_path = tmp_path / "jobs.db"
    with closing(sqlite3.connect(db_path)) as con, con:
        con.execute(
            """
            CREATE TABLE Jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT,
                CompanyName TEXT,
                Location TEXT,
                JobURL TEXT,
                Applied INTEGER,
                Status TEXT,
                DateApplied DATE,
                Notes TEXT,
                Deadline DATE,
                Priority TEXT
            )
            """
        )
        con.execute(
            """
            INSERT INTO Jobs (
                JobID, Position, CompanyName, Location, JobURL,
                Applied, Status, DateApplied, Notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                66,
                "Funksjonell rådgiver",
                "Universitetet i Sørøst-Norge",
                "Vestfold",
                "https://example.com/old-usn",
                1,
                "Søkt",
                "2026-12-01",
                "Trukket av arbeidsgiver. Ny utlysning forventes.",
            ),
        )
        before = con.execute("SELECT * FROM Jobs").fetchall()

    loaded_paths = []
    original_loader = job_agent.load_withdrawn_applied_jobs

    def tracked_loader(path):
        loaded_paths.append(path)
        return original_loader(path)

    monkeypatch.setattr(job_agent, "load_withdrawn_applied_jobs", tracked_loader)
    candidate = {"url": "https://example.com/new-usn"}

    def discover_candidates(
        profile, *, search_service, arbeidsplassen_provider, db_path,
        diagnostics=None,
    ):
        return [candidate]

    async def evaluate_candidate(
        candidate, *, page_reader, db_path, candidate_profile,
    ):
        return {
            "verified": True,
            "duplicate": False,
            "continue_evaluation": False,
            "job_score": 85,
            "recommendation": "VURDER",
            "job_ad": {
                "position": "Funksjonell rådgiver",
                "company": "Universitetet i Sørøst-Norge (USN)",
                "location": "Vestfold",
                "url": candidate["url"],
            },
        }

    result = await job_agent.run_daily_job_workflow(
        today=date(2026, 12, 10),
        db_path=db_path,
        search_service=object(),
        page_reader=object(),
        discover_candidates_func=discover_candidates,
        evaluate_candidate_func=evaluate_candidate,
        persist_candidate_func=None,
        verify_action_queue_job_func=None,
    )

    with closing(sqlite3.connect(db_path)) as con:
        after = con.execute("SELECT * FROM Jobs").fetchall()

    assert after == before
    assert loaded_paths == [db_path]
    assert len(result["republication_matches"]) == 1
    assert result["republication_matches"][0]["previous_job_id"] == 66


@pytest.mark.anyio
async def test_daily_workflow_searches_withdrawn_usn_job(monkeypatch):
    from datetime import date

    import src.job_agent as job_agent

    search_calls = []

    class FakeSearchService:
        def search(self, query):
            search_calls.append(query)
            return []

    previous_usn_job = {
        "id": 66,
        "title": "Funksjonell rådgiver",
        "employer": "Universitetet i Sørøst-Norge",
        "location": "Vestfold / Drammen",
        "status": "withdrawn",
        "application_status": "applied",
    }

    def fake_discover(profile, **kwargs):
        return []

    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])

    await job_agent.run_daily_job_workflow(
        today=date(2026, 12, 10),
        db_path=None,
        search_service=FakeSearchService(),
        page_reader=object(),
        discover_candidates_func=fake_discover,
        load_previous_jobs_func=lambda db_path: [previous_usn_job],
        enable_republication_search=True,
        persist_candidate_func=None,
        verify_action_queue_job_func=None,
    )

    expected_query = (
        "Funksjonell rådgiver "
        "Universitetet i Sørøst-Norge"
    )

    assert expected_query in search_calls


@pytest.mark.anyio
async def test_workflow_republication_search_candidate_flow(monkeypatch):
    from datetime import date
    from types import SimpleNamespace

    import src.job_agent as job_agent

    search_calls = []
    evaluated_urls = []
    old_url = "https://arbeidsplassen.nav.no/stillinger/stilling/old-usn"
    new_url = "https://arbeidsplassen.nav.no/stillinger/stilling/new-usn"
    previous_job = {
        "id": 66,
        "title": "Funksjonell rådgiver",
        "employer": "Universitetet i Sørøst-Norge",
        "location": "Vestfold / Drammen",
        "url": old_url,
        "status": "withdrawn",
        "application_status": "applied",
    }

    class FakeSearchService:
        def search(self, query):
            search_calls.append(query)
            return [
                SimpleNamespace(
                    title="Funksjonell rådgiver",
                    url=new_url,
                    content="Universitetet i Sørøst-Norge",
                ),
                SimpleNamespace(
                    title="Funksjonell rådgiver",
                    url=old_url,
                    content="Tidligere annonse",
                ),
                SimpleNamespace(
                    title="Funksjonell rådgiver",
                    url=new_url,
                    content="Duplikat",
                ),
                SimpleNamespace(
                    title="Funksjonell rådgiver",
                    url="https://example.com/untrusted-usn",
                    content="Ikke verifisert kilde",
                ),
            ]

    def fake_discover(profile, **kwargs):
        return []

    async def fake_evaluate(candidate, **kwargs):
        evaluated_urls.append(candidate["url"])
        return {"verified": False, "continue_evaluation": False}

    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])
    result = await job_agent.run_daily_job_workflow(
        today=date(2026, 12, 10),
        db_path=None,
        search_service=FakeSearchService(),
        page_reader=object(),
        discover_candidates_func=fake_discover,
        evaluate_candidate_func=fake_evaluate,
        evaluate_arbeidsplassen_candidate_func=fake_evaluate,
        verify_action_queue_job_func=None,
        read_finn_result_page_candidates_func=None,
        load_previous_jobs_func=lambda db_path: [previous_job],
        persist_candidate_func=None,
        enable_republication_search=True,
    )

    expected_query = (
        "Funksjonell rådgiver "
        "Universitetet i Sørøst-Norge"
    )
    assert expected_query in search_calls
    urls = {candidate["url"] for candidate in result["new_candidates"]}
    assert new_url in urls
    assert old_url not in urls
    assert urls == {new_url}
    assert evaluated_urls == [new_url]


@pytest.mark.anyio
async def test_republication_search_filters_existing_candidates_and_database_jobs(
    tmp_path, monkeypatch,
):
    import sqlite3
    from contextlib import closing
    from datetime import date
    from types import SimpleNamespace

    import src.job_agent as job_agent

    db_path = tmp_path / "jobs.db"
    stored_url = "https://www.finn.no/job/ad/123"
    discovered_url = "https://www.finn.no/job/ad/456"
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("CREATE TABLE Jobs (JobURL TEXT)")
        connection.execute("INSERT INTO Jobs VALUES (?)", (stored_url,))

    class FakeSearchService:
        def search(self, query):
            return [
                SimpleNamespace(title="Stilling", url=url, content="")
                for url in (stored_url, discovered_url)
            ]

    def fake_discover(profile, **kwargs):
        return [{"url": discovered_url}]

    async def fake_evaluate(candidate, **kwargs):
        return {"verified": False, "continue_evaluation": False}

    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])
    result = await job_agent.run_daily_job_workflow(
        today=date(2026, 12, 10),
        db_path=db_path,
        search_service=FakeSearchService(),
        page_reader=object(),
        discover_candidates_func=fake_discover,
        evaluate_candidate_func=fake_evaluate,
        load_previous_jobs_func=lambda path: [{
            "title": "Funksjonell rådgiver",
            "employer": "Universitetet i Sørøst-Norge",
            "status": "withdrawn",
            "application_status": "applied",
        }],
        enable_republication_search=True,
        persist_candidate_func=None,
        verify_action_queue_job_func=None,
    )

    assert [candidate["url"] for candidate in result["new_candidates"]] == [
        discovered_url
    ]
    with closing(sqlite3.connect(db_path)) as connection:
        assert connection.execute("SELECT JobURL FROM Jobs").fetchall() == [
            (stored_url,)
        ]


@pytest.mark.anyio
async def test_workflow_republication_search_is_disabled_by_default(monkeypatch):
    import inspect
    from datetime import date

    import src.job_agent as job_agent

    search_calls = []

    class FakeSearchService:
        def search(self, query):
            search_calls.append(query)
            return []

    previous_job = {
        "id": 66,
        "title": "Funksjonell rådgiver",
        "employer": "Universitetet i Sørøst-Norge",
        "status": "withdrawn",
        "application_status": "applied",
    }

    def fake_discover(profile, **kwargs):
        return []

    monkeypatch.setattr(job_agent, "get_job_action_queue", lambda **kwargs: [])
    existing_workflow_kwargs = {
        "today": date(2026, 12, 10),
        "db_path": None,
        "search_service": FakeSearchService(),
        "page_reader": object(),
        "discover_candidates_func": fake_discover,
        "load_previous_jobs_func": lambda db_path: [previous_job],
        "persist_candidate_func": None,
        "verify_action_queue_job_func": None,
    }
    assert "enable_republication_search" not in existing_workflow_kwargs

    await job_agent.run_daily_job_workflow(**existing_workflow_kwargs)

    assert search_calls == []
    assert (
        inspect.signature(job_agent.run_daily_job_workflow)
        .parameters["enable_republication_search"]
        .default
        is False
    )


@pytest.mark.anyio
async def test_daily_job_workflow_reports_usn_republication(tmp_path):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"
    previous_usn_job = {
        "id": 42,
        "employer": "Universitetet i Sørøst-Norge",
        "title": "Funksjonell rådgiver",
        "location": "Drammen",
        "status": "withdrawn",
        "application_status": "applied",
        "url": "https://example.com/old-usn",
    }

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                JobURL TEXT,
                Applied INTEGER,
                Status TEXT,
                DateApplied DATE,
                Deadline DATE,
                Notes TEXT,
                Priority TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs (
                JobID, Position, CompanyName, Location, JobURL,
                Applied, Status, DateApplied
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                previous_usn_job["id"],
                previous_usn_job["title"],
                previous_usn_job["employer"],
                previous_usn_job["location"],
                previous_usn_job["url"],
                1,
                previous_usn_job["status"],
                "2026-10-01",
            ),
        )
        before = connection.execute("SELECT * FROM jobs").fetchall()

    candidate = {
        "url": "https://example.com/new-usn",
    }

    def discover_candidates(
        profile, *, search_service, arbeidsplassen_provider, db_path,
        diagnostics=None,
    ):
        return [candidate]

    async def evaluate_candidate(
        candidate, *, page_reader, db_path, candidate_profile,
    ):
        return {
            "verified": True,
            "duplicate": False,
            "continue_evaluation": False,
            "job_score": 85,
            "recommendation": "VURDER",
            "job_ad": {
                "position": "Funksjonell rådgiver",
                "company": "Universitetet i Sørøst-Norge (USN)",
                "location": "Drammen",
                "url": candidate["url"],
            },
        }

    result = await run_daily_job_workflow(
        today=date(2026, 12, 10),
        db_path=db_path,
        search_service=object(),
        page_reader=object(),
        discover_candidates_func=discover_candidates,
        evaluate_candidate_func=evaluate_candidate,
        load_previous_jobs_func=lambda db_path: [previous_usn_job],
    )

    with sqlite3.connect(db_path) as connection:
        after = connection.execute("SELECT * FROM jobs").fetchall()

    assert result["new_candidates"] == [candidate]
    assert result["evaluated_candidates"][0]["candidate"] == candidate
    assert result["created_count"] == 0
    assert after == before
    assert len(result["republication_matches"]) == 1
    match = result["republication_matches"][0]
    assert match["candidate"] == candidate
    assert match["previous_job_id"] == 42
    assert match["requires_confirmation"] is True
    assert match["job_ad"] == {
        "position": "Funksjonell rådgiver",
        "company": "Universitetet i Sørøst-Norge (USN)",
        "location": "Drammen",
        "url": "https://example.com/new-usn",
    }


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_v1_acceptance(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow
    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"
    today = date(2026, 12, 8)

    applied_url = (
        "https://example.com/jobs/already-applied"
    )
    relevant_url = (
        "https://example.com/jobs/systemforvalter"
    )
    rejected_url = (
        "https://example.com/jobs/senior-developer"
    )

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE,
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Location,
                Deadline,
                JobURL,
                Applied,
                Status,
                DateApplied,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                116,
                "End User Support Analyst",
                "Existing AS",
                "Oslo",
                "2026-12-09",
                applied_url,
                1,
                "Søkt",
                "2026-12-07",
                "Originalt notat",
                "Høy",
            ),
        )

    candidates = [
        {
            "title": "End User Support Analyst",
            "url": applied_url,
            "query": "IT-support Oslo",
        },
        {
            "title": "Systemforvalter",
            "url": relevant_url,
            "query": "systemforvalter Drammen",
        },
        {
            "title": "Senior Developer",
            "url": rejected_url,
            "query": "developer Oslo",
        },
    ]

    job_ads = {
        applied_url: {
            "position": "End User Support Analyst",
            "company": "Existing AS",
            "location": "Oslo",
            "deadline": date(2026, 12, 9),
            "url": applied_url,
            "commute_minutes": 55,
            "requirements": [],
        },
        relevant_url: {
            "position": "Systemforvalter",
            "company": "Relevant AS",
            "location": "Drammen",
            "deadline": date(2026, 12, 10),
            "url": relevant_url,
            "commute_minutes": 30,
            "requirements": [],
        },
        rejected_url: {
            "position": "Senior Developer",
            "company": "Rejected AS",
            "location": "Oslo",
            "deadline": date(2026, 12, 10),
            "url": rejected_url,
            "commute_minutes": 45,
            "requirements": [],
        },
    }

    class FakeSearchService:
        pass

    class FakePageReader:
        pass

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return candidates

    async def evaluate_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        job_ad = job_ads[candidate["url"]]

        duplicate_result = evaluate_job_ad(
            job_ad,
            db_path=db_path,
            candidate_profile=candidate_profile,
            today=today,
        )

        if duplicate_result["duplicate"]:
            duplicate_result["job_ad"] = job_ad
            return duplicate_result

        if candidate["url"] == rejected_url:
            return {
                "duplicate": False,
                "existing_job": None,
                "continue_evaluation": True,
                "job_score": 30,
                "recommendation": "STYR UNNA",
                "job_ad": job_ad,
            }

        return {
            "duplicate": False,
            "existing_job": None,
            "continue_evaluation": True,
            "job_score": 85,
            "recommendation": "SØK",
            "job_ad": job_ad,
        }

    from src.job_agent import add_job_candidate as _opt_in_persist

    workflow_kwargs = {
        "persist_candidate_func": _opt_in_persist,
        "today": today,
        "db_path": db_path,
        "search_service": FakeSearchService(),
        "page_reader": FakePageReader(),
        "search_jobs_func": fake_search_jobs,
        "evaluate_candidate_func": evaluate_candidate,
        "candidate_profile": {
            "skills": {},
        },
    }

    first_result = await run_daily_job_workflow(
        verify_action_queue_job_func=None,
        **workflow_kwargs
    )

    with sqlite3.connect(db_path) as connection:
        connection.row_factory = sqlite3.Row

        state_after_first_run = [
            dict(row)
            for row in connection.execute(
                """
                SELECT
                    JobID,
                    Position,
                    CompanyName,
                    Location,
                    Deadline,
                    JobURL,
                    Applied,
                    Status,
                    DateApplied,
                    Notes,
                    Priority
                FROM jobs
                ORDER BY JobID
                """
            ).fetchall()
        ]

    second_result = await run_daily_job_workflow(
        verify_action_queue_job_func=None,
        **workflow_kwargs
    )

    with sqlite3.connect(db_path) as connection:
        connection.row_factory = sqlite3.Row

        state_after_second_run = [
            dict(row)
            for row in connection.execute(
                """
                SELECT
                    JobID,
                    Position,
                    CompanyName,
                    Location,
                    Deadline,
                    JobURL,
                    Applied,
                    Status,
                    DateApplied,
                    Notes,
                    Priority
                FROM jobs
                ORDER BY JobID
                """
            ).fetchall()
        ]

    assert first_result["created_count"] == 1
    assert first_result["duplicate_count"] == 1

    assert second_result["created_count"] == 0
    assert second_result["duplicate_count"] == 2

    assert state_after_second_run == (
        state_after_first_run
    )

    assert len(state_after_second_run) == 2

    applied_job = next(
        job
        for job in state_after_second_run
        if job["JobURL"] == applied_url
    )

    assert applied_job["Applied"] == 1
    assert applied_job["Status"] == "Søkt"
    assert applied_job["DateApplied"] == (
        "2026-12-07"
    )
    assert applied_job["Notes"] == (
        "Originalt notat"
    )
    assert applied_job["Priority"] == "Høy"

    relevant_jobs = [
        job
        for job in state_after_second_run
        if job["JobURL"] == relevant_url
    ]

    assert len(relevant_jobs) == 1
    assert relevant_jobs[0]["Applied"] == 0
    assert relevant_jobs[0]["Status"] == "Vurderes"
    assert relevant_jobs[0]["Deadline"] == (
        "2026-12-10"
    )

    assert all(
        job["JobURL"] != rejected_url
        for job in state_after_second_run
    )

    assert [
        job["JobURL"]
        for job in first_result["action_queue"]
    ] == [
        relevant_url
    ]

    assert [
        job["JobURL"]
        for job in second_result["action_queue"]
    ] == [
        relevant_url
    ]


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_rebuilds_action_queue_after_persist(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import add_job_candidate, run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    candidate = {
        "title": "Systemforvalter",
        "url": "https://example.com/jobs/systemforvalter",
        "query": "systemforvalter Drammen",
    }

    class FakeSearchService:
        pass

    class FakePageReader:
        pass

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return [candidate]

    async def fake_evaluate_job_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        return {
            "duplicate": False,
            "continue_evaluation": True,
            "job_score": 85,
            "recommendation": "SØK",
            "job_ad": {
                "position": "Systemforvalter",
                "company": "Example AS",
                "location": "Drammen",
                "deadline": "2026-12-10",
                "url": candidate["url"],
            },
        }

    result = await run_daily_job_workflow(
        today=date(2026, 12, 8),
        db_path=db_path,
        search_service=FakeSearchService(),
        page_reader=FakePageReader(),
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=fake_evaluate_job_candidate,
        verify_action_queue_job_func=None,
        persist_candidate_func=add_job_candidate,
    )

    assert result["created_count"] == 1

    assert [
        job["Position"]
        for job in result["action_queue"]
    ] == [
        "Systemforvalter"
    ]

    assert result["action_queue"][0]["Deadline"] == (
        "2026-12-10"
    )

    assert result["action_queue"][0]["Applied"] == 0
    assert result["action_queue"][0]["Status"] == "Vurderes"


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_is_idempotent_for_same_candidate(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow
    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE,
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    candidate = {
        "title": "Systemforvalter",
        "url": "https://example.com/jobs/systemforvalter",
        "query": "systemforvalter Drammen",
    }

    job_ad = {
        "position": "Systemforvalter",
        "company": "Example AS",
        "location": "Drammen",
        "deadline": date(2026, 12, 10),
        "url": candidate["url"],
        "commute_minutes": 45,
        "requirements": [
            {
                "skill": "Power BI",
                "required": True,
            }
        ],
    }

    class FakeSearchService:
        pass

    class FakePageReader:
        pass

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return [candidate]

    async def fake_evaluate_job_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        result = evaluate_job_ad(
            job_ad,
            db_path=db_path,
            candidate_profile=candidate_profile,
            scores={
                "professional_match": 30,
                "requirements_match": 15,
                "energy_match": 15,
                "accommodation_potential": 10,
                "commute": 10,
                "career_value": 10,
                "technology_communication": 5,
                "deadline_priority": 5,
            },
            today=date(2026, 12, 8),
        )

        result["job_ad"] = job_ad

        return result

    from src.job_agent import add_job_candidate as _opt_in_persist

    workflow_kwargs = {
        "persist_candidate_func": _opt_in_persist,
        "today": date(2026, 12, 8),
        "db_path": db_path,
        "search_service": FakeSearchService(),
        "page_reader": FakePageReader(),
        "search_jobs_func": fake_search_jobs,
        "evaluate_candidate_func": fake_evaluate_job_candidate,
        "candidate_profile": {
            "skills": {
                "Power BI": {
                    "status": "documented",
                    "evidence": [
                        "Data og BI: Power BI, DAX og Power Query."
                    ],
                    "evidence_types": [
                        "competence"
                    ],
                }
            },
        },
    }

    first_result = await run_daily_job_workflow(
        verify_action_queue_job_func=None,
        **workflow_kwargs
    )

    with sqlite3.connect(db_path) as connection:
        first_count = connection.execute(
            "SELECT COUNT(*) FROM jobs"
        ).fetchone()[0]

    second_result = await run_daily_job_workflow(
        verify_action_queue_job_func=None,
        **workflow_kwargs
    )

    with sqlite3.connect(db_path) as connection:
        second_count = connection.execute(
            "SELECT COUNT(*) FROM jobs"
        ).fetchone()[0]

    assert first_count == 1
    assert second_count == 1

    assert first_result["created_count"] == 1
    assert first_result["duplicate_count"] == 0

    assert second_result["created_count"] == 0
    assert second_result["duplicate_count"] == 1


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_preserves_applied_job_status(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"
    job_url = "https://example.com/jobs/systemforvalter"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE,
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                Position,
                CompanyName,
                Location,
                Deadline,
                JobURL,
                Applied,
                Status,
                DateApplied
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "Systemforvalter",
                "Example AS",
                "Drammen",
                "2026-12-10",
                job_url,
                1,
                "Søkt",
                "2026-12-07",
            ),
        )

    candidate = {
        "title": "Systemforvalter",
        "url": job_url,
        "query": "systemforvalter Drammen",
    }

    class FakeSearchService:
        pass

    class FakePageReader:
        pass

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return [candidate]

    async def fake_evaluate_job_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        with sqlite3.connect(db_path) as connection:
            duplicate = connection.execute(
                """
                SELECT 1
                FROM jobs
                WHERE JobURL = ?
                """,
                (candidate["url"],),
            ).fetchone()

        return {
            "duplicate": duplicate is not None,
            "continue_evaluation": True,
            "job_score": 85,
            "recommendation": "SØK",
            "job_ad": {
                "position": "Systemforvalter",
                "company": "Example AS",
                "location": "Drammen",
                "deadline": "2026-12-10",
                "url": candidate["url"],
            },
        }

    result = await run_daily_job_workflow(
        today=date(2026, 12, 8),
        db_path=db_path,
        search_service=FakeSearchService(),
        page_reader=FakePageReader(),
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=fake_evaluate_job_candidate,
    )

    with sqlite3.connect(db_path) as connection:
        rows = connection.execute(
            """
            SELECT
                JobURL,
                Applied,
                Status,
                DateApplied
            FROM jobs
            WHERE JobURL = ?
            """,
            (job_url,),
        ).fetchall()

    assert rows == [
        (
            job_url,
            1,
            "Søkt",
            "2026-12-07",
        )
    ]

    assert result["duplicate_count"] == 1
    assert result["created_count"] == 0


@pytest.mark.anyio
async def test_daily_job_workflow_preserves_applied_job_state(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow
    from src.services.job_evaluation import evaluate_job_ad

    db_path = tmp_path / "jobs.db"
    job_url = "https://example.com/jobs/systemforvalter"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE,
                Notes TEXT,
                Priority TEXT
            )
            """
        )

        connection.execute(
            """
            INSERT INTO jobs (
                JobID,
                Position,
                CompanyName,
                Location,
                Deadline,
                JobURL,
                Applied,
                Status,
                DateApplied,
                Notes,
                Priority
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                116,
                "Systemforvalter",
                "Example AS",
                "Drammen",
                "2026-12-10",
                job_url,
                1,
                "Søkt",
                "2026-12-07",
                "Originalt notat",
                "Høy",
            ),
        )

    candidate = {
        "title": "Systemforvalter",
        "url": job_url,
        "query": "systemforvalter Drammen",
    }

    job_ad = {
        "position": "Systemforvalter",
        "company": "Example AS",
        "location": "Drammen",
        "deadline": date(2026, 12, 10),
        "url": job_url,
        "commute_minutes": 45,
        "requirements": [],
    }

    class FakeSearchService:
        pass

    class FakePageReader:
        pass

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return [candidate]

    async def evaluate_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        result = evaluate_job_ad(
            job_ad,
            db_path=db_path,
            candidate_profile=candidate_profile,
            today=date(2026, 12, 8),
        )
        result["job_ad"] = job_ad
        return result

    await run_daily_job_workflow(
        today=date(2026, 12, 8),
        db_path=db_path,
        search_service=FakeSearchService(),
        page_reader=FakePageReader(),
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=evaluate_candidate,
        candidate_profile={"skills": {}},
    )

    with sqlite3.connect(db_path) as connection:
        row = connection.execute(
            """
            SELECT
                Applied,
                Status,
                DateApplied,
                Notes,
                Priority
            FROM jobs
            WHERE JobID = ?
            """,
            (116,),
        ).fetchone()

        count = connection.execute(
            """
            SELECT COUNT(*)
            FROM jobs
            WHERE JobURL = ?
            """,
            (job_url,),
        ).fetchone()[0]

    assert row == (
        1,
        "Søkt",
        "2026-12-07",
        "Originalt notat",
        "Høy",
    )
    assert count == 1


@pytest.mark.anyio
async def test_daily_job_workflow_does_not_persist_incomplete_evaluation(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    candidate = {
        "title": "Systemforvalter",
        "url": "job-url",
        "query": "systemforvalter Drammen",
    }

    persisted = []

    def fake_discover_candidates(
        profile,
        *,
        search_service,
        arbeidsplassen_provider,
        db_path,
        diagnostics=None,
    ):
        return [candidate]

    async def fake_evaluate_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        return {
            "verified": True,
            "duplicate": False,
            "continue_evaluation": True,
            "job_ad": {
                "position": "Systemforvalter",
                "company": "Example AS",
                "location": "Drammen",
                "deadline": "2026-12-20",
                "url": candidate["url"],
            },
        }

    def fake_persist_candidate(**kwargs):
        persisted.append(kwargs)

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 10),
        db_path=db_path,
        search_service=object(),
        page_reader=object(),
        discover_candidates_func=fake_discover_candidates,
        evaluate_candidate_func=fake_evaluate_candidate,
        persist_candidate_func=fake_persist_candidate,
    )

    assert persisted == []
    assert result["created_count"] == 0


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_job_workflow_persists_relevant_candidate_to_database(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import add_job_candidate, run_daily_job_workflow

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    candidate = {
        "title": "Systemforvalter",
        "url": "https://example.com/jobs/systemforvalter",
        "query": "systemforvalter Drammen",
    }

    class FakeSearchService:
        pass

    class FakePageReader:
        pass

    def fake_search_jobs(
        profile,
        *,
        search_service,
        db_path,
        diagnostics=None,
    ):
        return [candidate]

    async def fake_evaluate_job_candidate(
        candidate,
        *,
        page_reader,
        db_path,
        candidate_profile,
    ):
        return {
            "duplicate": False,
            "continue_evaluation": True,
            "job_score": 85,
            "recommendation": "SØK",
            "job_ad": {
                "position": "Systemforvalter",
                "company": "Example AS",
                "location": "Drammen",
                "deadline": "2026-12-10",
                "url": candidate["url"],
            },
        }

    result = await run_daily_job_workflow(
        today=date(2026, 12, 8),
        db_path=db_path,
        search_service=FakeSearchService(),
        page_reader=FakePageReader(),
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=fake_evaluate_job_candidate,
        verify_action_queue_job_func=None,
        persist_candidate_func=add_job_candidate,
    )

    with sqlite3.connect(db_path) as connection:
        row = connection.execute(
            """
            SELECT
                Position,
                CompanyName,
                Location,
                Deadline,
                JobURL,
                Applied,
                Status
            FROM jobs
            """
        ).fetchone()

    assert row == (
        "Systemforvalter",
        "Example AS",
        "Drammen",
        "2026-12-10",
        "https://example.com/jobs/systemforvalter",
        0,
        "Vurderes",
    )

    assert result["created_count"] == 1
    assert result["duplicate_count"] == 0


def test_search_jobs_uses_duckduckgo_for_finn_search():
    from src.job_agent import search_jobs

    class FakeWebSearchService:
        def __init__(self):
            self.queries = []

        def search(self, query, time_range=None):
            self.queries.append(query)
            return []

    service = FakeWebSearchService()
    profile = {
        "preferred_roles": ["systemforvalter"],
        "preferred_locations": ["Drammen"],
    }

    results = search_jobs(
        profile,
        search_service=service,
    )

    assert service.queries[0] == (
        "!duckduckgo site:finn.no/job "
        "systemforvalter Drammen"
    )
    assert "systemforvalter Drammen" in service.queries
    assert results == []


def test_search_jobs_falls_back_to_google_when_duckduckgo_empty():
    from src.job_agent import search_jobs

    class FakeWebSearchService:
        def __init__(self):
            self.queries = []

        def search(self, query, time_range=None):
            self.queries.append(query)
            return []

    service = FakeWebSearchService()
    profile = {
        "preferred_roles": ["systemforvalter"],
        "preferred_locations": ["Drammen"],
    }

    results = search_jobs(
        profile,
        search_service=service,
        db_path=None,
    )

    finn_ddg = (
        "!duckduckgo site:finn.no/job "
        "systemforvalter Drammen"
    )
    finn_google = (
        "!google site:finn.no/job "
        "systemforvalter Drammen"
    )

    assert finn_ddg in service.queries
    assert finn_google in service.queries
    assert service.queries.index(finn_ddg) < (
        service.queries.index(finn_google)
    )
    assert "systemforvalter Drammen" in service.queries
    assert results == []


def test_search_jobs_keeps_google_fallback_and_general_results():
    from types import SimpleNamespace

    from src.job_agent import search_jobs

    finn_url = "https://www.finn.no/job/ad/123"
    general_url = "https://arbeidsplassen.nav.no/stillinger/stilling/456"

    class FakeWebSearchService:
        def search(self, query, time_range=None):
            if query.startswith("!duckduckgo"):
                return []
            return [
                SimpleNamespace(
                    title="Systemforvalter",
                    url=finn_url if query.startswith("!google") else general_url,
                    content="",
                )
            ]

    results = search_jobs(
        {
            "preferred_roles": ["systemforvalter"],
            "preferred_locations": ["Drammen"],
        },
        search_service=FakeWebSearchService(),
    )

    assert {result["url"] for result in results} == {finn_url, general_url}


def test_failed_approval_does_not_create_missing_jobs_database(tmp_path):
    from src.job_approval import (
        InvalidJobApprovalConfirmation,
        JobApprovalQueue,
    )

    db_path = tmp_path / "jobs.db"
    queue = JobApprovalQueue(
        db_path=db_path,
        queue_path=tmp_path / "approvals.db",
    )
    proposal = queue.propose({
        "position": "Systemforvalter",
        "company_name": "Test AS",
        "job_url": "https://example.test/job",
    })

    with pytest.raises(InvalidJobApprovalConfirmation):
        queue.approve_with_confirmation(
            proposal_id=proposal["proposal_id"],
            confirmation_token="invalid-token",
            session_hash="test-session",
            action="approve_job_proposal",
        )

    assert queue.get_proposal(proposal["proposal_id"])["status"] == "pending"
    assert not db_path.exists()


def test_job_approval_rejects_wal_mode_for_cross_database_atomicity(tmp_path):
    import hashlib
    import sqlite3

    from src.job_approval import (
        InvalidJobApprovalConfirmation,
        JobApprovalQueue,
    )

    db_path = tmp_path / "jobs.db"
    queue_path = tmp_path / "approvals.db"
    with sqlite3.connect(db_path) as connection:
        journal_mode = connection.execute(
            "PRAGMA journal_mode=WAL"
        ).fetchone()[0]
        connection.execute("""
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                JobURL TEXT UNIQUE
            )
        """)
    assert journal_mode.lower() == "wal"

    queue = JobApprovalQueue(
        db_path=db_path,
        queue_path=queue_path,
    )
    proposal = queue.propose({
        "position": "Systemforvalter",
        "company_name": "Test AS",
        "job_url": "https://example.test/wal-job",
    })
    session_hash = "test-session"
    confirmation_token = queue.issue_confirmation_token(
        proposal_id=proposal["proposal_id"],
        session_hash=session_hash,
        action="approve_job_proposal",
    )

    try:
        queue.approve_with_confirmation(
            proposal_id=proposal["proposal_id"],
            confirmation_token=confirmation_token,
            session_hash=session_hash,
            action="approve_job_proposal",
        )
    except InvalidJobApprovalConfirmation:
        approval_rejected = True
    else:
        approval_rejected = False

    token_hash = hashlib.sha256(
        confirmation_token.encode("utf-8")
    ).hexdigest()
    with sqlite3.connect(db_path) as connection:
        actual_journal_mode = connection.execute(
            "PRAGMA journal_mode"
        ).fetchone()[0]
        job_count = connection.execute(
            "SELECT COUNT(*) FROM jobs"
        ).fetchone()[0]
    with sqlite3.connect(queue_path) as connection:
        proposal_status = connection.execute(
            "SELECT status FROM proposals WHERE proposal_id = ?",
            (proposal["proposal_id"],),
        ).fetchone()[0]
        token_count = connection.execute(
            "SELECT COUNT(*) FROM confirmations WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()[0]

    assert {
        "journal_mode": actual_journal_mode.lower(),
        "approval_rejected": approval_rejected,
        "job_count": job_count,
        "proposal_status": proposal_status,
        "token_count": token_count,
    } == {
        "journal_mode": "wal",
        "approval_rejected": True,
        "job_count": 0,
        "proposal_status": "pending",
        "token_count": 1,
    }


def test_job_candidate_requires_explicit_approval(tmp_path):
    import sqlite3

    from src.job_approval import JobApprovalQueue

    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute("""
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes'
            )
        """)
        connection.execute(
            "INSERT INTO jobs (JobID, Position, CompanyName) VALUES (?, ?, ?)",
            (66, "Eksisterende", "Eksisterende AS"),
        )

    queue = JobApprovalQueue(db_path=db_path)
    first_proposal = queue.propose({
        "position": "Systemforvalter",
        "company_name": "Test AS",
        "location": "Drammen",
        "job_url": "https://example.com/job/1",
    })
    first_id = first_proposal["proposal_id"]
    second_proposal = queue.propose({
        "position": "Prosjektmedarbeider",
        "company_name": "Oslo kommune",
        "job_url": "https://example.test/oslo",
    })
    second_id = second_proposal["proposal_id"]

    assert first_id is not None
    assert second_id is not None
    assert first_id != second_id
    pending = queue.get_proposal(second_id)
    assert pending["status"] == "pending"

    with sqlite3.connect(db_path) as connection:
        before = connection.execute(
            "SELECT JobID, Position, CompanyName FROM jobs ORDER BY JobID"
        ).fetchall()
    assert before == [(66, "Eksisterende", "Eksisterende AS")]

    approved = queue.approve(
        proposal_id=first_id,
    )
    job_id = approved["job_id"]

    with sqlite3.connect(db_path) as connection:
        after = connection.execute(
            "SELECT JobID, Position, CompanyName, Location, JobURL "
            "FROM jobs ORDER BY JobID"
        ).fetchall()
    assert after == [
        (66, "Eksisterende", "Eksisterende AS", None, None),
        (job_id, "Systemforvalter", "Test AS", "Drammen", "https://example.com/job/1"),
    ]
    assert job_id != 66
    assert queue.get_proposal(first_id)["status"] == "approved"
    assert queue.get_proposal(second_id) == pending

    with pytest.raises(ValueError, match="already approved"):
        queue.approve(
            proposal_id=first_id,
        )

    with sqlite3.connect(db_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 2
    assert queue.get_proposal(second_id) == pending


@pytest.mark.parametrize("legacy_queue", [False, True])
def test_job_approval_preserves_location(tmp_path, legacy_queue):
    import sqlite3

    from src.job_approval import JobApprovalQueue

    db_path = tmp_path / "jobs.db"
    queue_path = tmp_path / "approvals.db"

    if legacy_queue:
        with sqlite3.connect(queue_path) as con:
            con.execute("""
                CREATE TABLE proposals (
                    proposal_id TEXT PRIMARY KEY,
                    position TEXT NOT NULL,
                    company_name TEXT NOT NULL,
                    job_url TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    job_id INTEGER
                )
            """)
            con.execute(
                "INSERT INTO proposals (proposal_id, position, company_name, job_url) "
                "VALUES (?, ?, ?, ?)",
                ("old-id", "Eksisterende", "Tidligere AS", "https://example.test/old"),
            )

    with sqlite3.connect(db_path) as con:
        con.execute("""
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                JobURL TEXT UNIQUE,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes'
            )
        """)

    queue = JobApprovalQueue(
        db_path=db_path,
        queue_path=queue_path,
    )

    first = queue.propose({
        "position": "Systemforvalter",
        "company_name": "Lindum",
        "location": "Drammen",
        "job_url": "https://example.test/lindum",
    })

    second = queue.propose({
        "position": "Prosjektmedarbeider",
        "company_name": "Oslo kommune",
        "location": "Oslo",
        "job_url": "https://example.test/oslo",
    })

    first_id = first["proposal_id"]
    second_id = second["proposal_id"]

    # Location skal bevares i forslagskøen.
    stored = queue.get_proposal(first_id)

    assert stored["location"] == "Drammen"

    # Ingen stillinger registreres før godkjenning.
    with sqlite3.connect(db_path) as con:
        count = con.execute(
            "SELECT COUNT(*) FROM jobs"
        ).fetchone()[0]

    assert count == 0

    # Godkjenn bare Lindum.
    approved = queue.approve(
        proposal_id=first_id,
    )

    assert approved["status"] == "approved"
    assert isinstance(approved["job_id"], int)

    # Kontroller Location og faktisk JobID.
    with sqlite3.connect(db_path) as con:
        rows = con.execute("""
            SELECT JobID, Position, Location
            FROM jobs
        """).fetchall()

    assert rows == [
        (
            approved["job_id"],
            "Systemforvalter",
            "Drammen",
        )
    ]

    # Oslo kommune skal fortsatt vente.
    pending = queue.get_proposal(second_id)

    assert pending["status"] == "pending"
    assert pending["location"] == "Oslo"

    without_location = queue.propose({
        "position": "Konsulent",
        "company_name": "Test AS",
        "job_url": "https://example.test/no-location",
    })
    assert without_location["location"] is None
    no_location_approval = queue.approve(proposal_id=without_location["proposal_id"])

    if legacy_queue:
        old_proposal = queue.get_proposal("old-id")
        assert old_proposal["position"] == "Eksisterende"
        assert old_proposal["status"] == "pending"
        assert old_proposal["location"] is None
        old_approval = queue.approve(proposal_id="old-id")

    with sqlite3.connect(db_path) as con:
        assert con.execute(
            "SELECT Location FROM jobs WHERE JobID = ?",
            (no_location_approval["job_id"],),
        ).fetchone() == (None,)
        if legacy_queue:
            assert con.execute(
                "SELECT Position, Location FROM jobs WHERE JobID = ?",
                (old_approval["job_id"],),
            ).fetchone() == ("Eksisterende", None)

    assert queue.get_proposal(second_id) == pending


def test_format_daily_job_recommendations_handles_incomplete_candidate():
    from src.job_agent import format_daily_job_recommendations

    recommendations = [
        {
            "source": "new_candidate",
            "action": "VURDER",
            "reason": None,
            "candidate": {
                "position": "Systemforvalter",
                "url": "https://example.com/job/123",
            },
        }
    ]

    result = format_daily_job_recommendations(recommendations)

    assert "VURDER" in result
    assert "Systemforvalter" in result
    assert "ANNONSE:" in result
    assert "https://example.com/job/123" in result
    assert "None" not in result


def _finn_json_ld_snapshot(description, trailing_html=""):
    import json

    job_posting = {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Data Engineer",
        "description": description,
    }

    return (
        '<script type="application/ld+json">'
        + json.dumps(
            {"script:ld+json": job_posting},
            ensure_ascii=False,
        )
        + "</script>"
        + trailing_html
    )


def test_structure_job_advertisement_excludes_finn_preferred_items_from_required():
    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    snapshot = _finn_json_ld_snapshot(
        "<h3>Kvalifikasjoner</h3>"
        "<p><strong>Du må ha:</strong></p>"
        "<ul>"
        "<li>Minimum tre års relevant arbeidserfaring.</li>"
        "<li>Erfaring med kodebasert ETL/ELT.</li>"
        "</ul>"
        "<p><strong>Det er en fordel om du har erfaring med:"
        "</strong></p>"
        "<ul><li>Snowflake.</li><li>Utvikling i dbt.</li></ul>"
        "<h3>Personlige egenskaper</h3>"
    )

    result = structure_job_advertisement(snapshot)

    assert result["required"] == [
        "Minimum tre års relevant arbeidserfaring.",
        "Erfaring med kodebasert ETL/ELT.",
    ]
    assert result["requirements"] == [
        {"skill": "kodebasert ETL/ELT", "required": True},
    ]


def test_structure_job_advertisement_ignores_finn_ai_summary_qualifications():
    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    snapshot = _finn_json_ld_snapshot(
        "<p>Vi tror du har:</p>"
        "<ul><li>Erfaring med utvikling i C#/.NET.</li></ul>",
        trailing_html=(
            '<div><h3 class="t4">Kvalifikasjoner</h3>'
            '<ul class="list-disc">'
            "<li>Erfaring med utvikling i C#/.NET</li>"
            "<li>Erfaring med Azure og skyarkitektur</li>"
            "</ul></div>"
            '<w-badge class="ai-badge">AI-generert</w-badge>'
        ),
    )

    result = structure_job_advertisement(snapshot)

    assert result["required"] == []
    assert result["requirements"] == []


@pytest.mark.parametrize(
    ("deadline", "expected"),
    [
        ("2026-12-20", 5),
        ("2027-01-04", 0),
        ("4.1.2027", 0),
        ("", None),
    ],
)
def test_calculate_deadline_priority_accepts_iso_string_deadline(
    deadline,
    expected,
):
    from datetime import date

    from src.job_agent import calculate_deadline_priority

    assert calculate_deadline_priority(
        {"deadline": deadline},
        today=date(2026, 12, 17),
    ) == expected


@pytest.mark.anyio
async def test_evaluate_job_candidate_forwards_today_to_deadline_priority(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import evaluate_job_candidate
    from src.services.ego_browser import EgoBrowserReadResult

    class FakePageReader:
        async def read_page(self, url: str, **kwargs):
            return EgoBrowserReadResult(
                task_space_id=1,
                page="job-page",
                title="BI-konsulent",
                url=url,
                snapshot=(
                    "Stilling: BI-konsulent\n"
                    "Arbeidsgiver: Eksempel AS\n"
                    "Sted: Drammen\n"
                    "Søknadsfrist: 2026-12-20\n"
                ),
            )

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, "
            "Position TEXT NOT NULL, CompanyName TEXT NOT NULL, "
            "JobURL TEXT)"
        )

    result = await evaluate_job_candidate(
        {"url": "https://example.com/jobs/bi-123"},
        page_reader=FakePageReader(),
        db_path=db_path,
        today=date(2026, 12, 17),
    )

    assert result["deadline_priority"] == 5


@pytest.mark.anyio
async def test_daily_job_workflow_forwards_today_to_default_evaluators(
    tmp_path,
):
    import sqlite3
    from datetime import date

    from src.job_agent import run_daily_job_workflow
    from src.services.ego_browser import EgoBrowserReadResult

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )

    class FakePageReader:
        async def read_page(self, url: str, **kwargs):
            return EgoBrowserReadResult(
                task_space_id=1,
                page="job-page",
                title="BI-konsulent",
                url=url,
                snapshot=(
                    "Stilling: BI-konsulent\n"
                    "Arbeidsgiver: Eksempel AS\n"
                    "Sted: Drammen\n"
                    "Søknadsfrist: 2026-12-20\n"
                ),
            )

    class FakeProvider:
        def fetch_job_ad(self, candidate):
            return {
                "position": "Systemforvalter",
                "company": "Eksempel AS",
                "url": candidate["url"],
                "deadline": "2026-12-20",
                "description": "Stilling: Systemforvalter",
            }

    def fake_discover(profile, **kwargs):
        return [
            {
                "source": "arbeidsplassen",
                "url": "https://example.test/api/v1/feedentry/1",
            },
            {
                "source": "web",
                "url": "https://www.finn.no/job/ad/123",
            },
        ]

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 17),
        db_path=db_path,
        search_service=object(),
        page_reader=FakePageReader(),
        arbeidsplassen_provider=FakeProvider(),
        discover_candidates_func=fake_discover,
        persist_candidate_func=None,
        verify_action_queue_job_func=None,
    )

    assert [
        item["evaluation"].get("deadline_priority")
        for item in result["evaluated_candidates"]
    ] == [5, 5]


class _EmptySearchService:
    def search(self, query):
        return []


def test_discover_job_candidates_requests_direct_finn_search_pages():
    from urllib.parse import parse_qs, urlparse

    from src.job_agent import discover_job_candidates

    profile = {
        "preferred_roles": ["dataanalyse", "Power BI"],
        "preferred_locations": ["Oslo", "Drammen"],
        "excluded_locations": ["Østfold"],
    }
    requests = []

    discover_job_candidates(
        profile,
        search_service=_EmptySearchService(),
        result_page_requests=requests,
    )

    direct = [
        request
        for request in requests
        if urlparse(request["page_url"]).path == "/job/search"
        and urlparse(request["page_url"]).hostname == "www.finn.no"
    ]

    assert [request["query"] for request in direct] == [
        "dataanalyse",
        "Power BI",
        "dataanalyse Oslo",
        "dataanalyse Drammen",
        "Power BI Oslo",
        "Power BI Drammen",
    ]
    assert [
        parse_qs(urlparse(request["page_url"]).query)["q"]
        for request in direct
    ] == [[request["query"]] for request in direct]
    assert {request["max_candidates"] for request in direct} == {10}
    assert not any("Østfold" in request["query"] for request in direct)


def test_discover_job_candidates_keeps_existing_behavior_with_custom_search():
    from src.job_agent import discover_job_candidates

    requests = []

    result = discover_job_candidates(
        {
            "preferred_roles": ["dataanalyse"],
            "preferred_locations": ["Oslo"],
        },
        search_service=_EmptySearchService(),
        search_jobs_func=lambda profile, **kwargs: [
            {"url": "https://www.finn.no/job/ad/1", "title": "A"}
        ],
        result_page_requests=requests,
    )

    assert requests == []
    assert [c["url"] for c in result] == [
        "https://www.finn.no/job/ad/1"
    ]


@pytest.mark.anyio
async def test_daily_job_workflow_discovers_finn_ads_directly(
    tmp_path,
):
    import sqlite3
    from datetime import date
    from urllib.parse import parse_qs, urlparse

    from src.job_agent import run_daily_job_workflow
    from src.services.ego_browser import EgoBrowserReadResult

    db_path = tmp_path / "jobs.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                JobID INTEGER PRIMARY KEY,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                Notes TEXT,
                Priority TEXT
            )
            """
        )
        connection.execute(
            "INSERT INTO jobs (Position, CompanyName, JobURL) "
            "VALUES ('Kjent', 'Eksempel AS', "
            "'https://www.finn.no/job/ad/222')"
        )

    class FakePageReader:
        def __init__(self):
            self.queries = []

        async def read_page(self, url, **kwargs):
            query = parse_qs(urlparse(url).query)["q"][0]
            self.queries.append(query)

            if "Drammen" in query:
                raise RuntimeError("FINN unavailable")

            if query == "dataanalyse":
                snapshot = (
                    '<a href="https://www.finn.no/job/ad/111">A</a>'
                    '<a href="https://www.finn.no/job/ad/222">B</a>'
                    '<a href="https://www.finn.no/job/ad/111">C</a>'
                    '<a href="https://example.com/job/ad/333">D</a>'
                )
            else:
                snapshot = "<html>Ingen treff</html>"

            return EgoBrowserReadResult(
                task_space_id=1,
                page="p",
                title="FINN",
                url=url,
                snapshot=snapshot,
            )

    reader = FakePageReader()

    async def fake_evaluate(candidate, **kwargs):
        return {"verified": False}

    result = await run_daily_job_workflow(
        load_previous_jobs_func=lambda db_path: [],
        today=date(2026, 12, 17),
        db_path=db_path,
        search_service=_EmptySearchService(),
        page_reader=reader,
        evaluate_candidate_func=fake_evaluate,
        persist_candidate_func=None,
        verify_action_queue_job_func=None,
    )

    assert [c["url"] for c in result["new_candidates"]] == [
        "https://www.finn.no/job/ad/111"
    ]
    assert "dataanalyse" in reader.queries
    assert any("Drammen" in query for query in reader.queries)
    assert not any("Østfold" in query for query in reader.queries)


def _direct_finn_requests(profile):
    from src.job_agent import build_direct_finn_result_page_requests

    return build_direct_finn_result_page_requests(profile)


def test_direct_finn_requests_respect_budget_and_keep_priorities():
    from src.job_agent import MAX_DIRECT_FINN_REQUESTS

    roles = [f"rolle{i}" for i in range(14)]
    requests = _direct_finn_requests(
        {
            "preferred_roles": roles,
            "preferred_locations": ["Drammen", "Asker", "Oslo"],
            "excluded_locations": ["Østfold"],
        }
    )
    queries = [request["query"] for request in requests]

    assert len(requests) <= MAX_DIRECT_FINN_REQUESTS < 42
    assert queries[:14] == roles
    assert "rolle0 Drammen" in queries
    assert any(query.endswith(" Asker") for query in queries)
    assert any(query.endswith(" Oslo") for query in queries)
    assert any(query.startswith("rolle13 ") for query in queries)
    assert not any("Østfold" in query for query in queries)


def test_direct_finn_requests_have_no_duplicate_pages():
    requests = _direct_finn_requests(
        {
            "preferred_roles": ["Azure", "azure", "Power BI"],
            "preferred_locations": ["Oslo", "oslo"],
        }
    )
    urls = [request["page_url"].lower() for request in requests]

    assert len(urls) == len(set(urls))
    assert [request["query"] for request in requests][:2] == [
        "Azure",
        "Power BI",
    ]


def test_direct_finn_requests_cover_reference_role_queries():
    from src.job_agent import default_job_search_profile

    queries = [
        request["query"]
        for request in _direct_finn_requests(
            default_job_search_profile()
        )
    ]

    assert "data engineer" in queries
    assert "Azure" in queries


def _finn_description_snapshot(description_html):
    import json

    return (
        '<script type="application/ld+json">'
        + json.dumps(
            {
                "script:ld+json": {
                    "@type": "JobPosting",
                    "title": "Utvikler",
                    "description": description_html,
                    "hiringOrganization": {"name": "Eksempel AS"},
                }
            }
        )
        + "</script>"
    )


def test_structure_job_advertisement_extracts_must_have_skills_without_preferences():
    from src.services.job_advertisement import (
        structure_job_advertisement,
    )

    snapshot = _finn_description_snapshot(
        "<h3>Kvalifikasjoner</h3><p><strong>Du må ha:</strong></p><ul>"
        "<li>Erfaring med kodebasert ETL/ELT, gjerne dbt og Git.</li>"
        "<li>God erfaring med datamodellering, for eksempel "
        "dimensjonsmodellering, historikk og lagdelte modeller.</li>"
        "<li>Gode ferdigheter i SQL.</li></ul>"
    )

    result = structure_job_advertisement(snapshot)

    assert [r["skill"] for r in result["requirements"]] == [
        "kodebasert ETL/ELT",
        "datamodellering",
        "SQL",
    ]


def test_match_requirement_matches_composite_skill_when_all_parts_documented():
    from src.services.candidate_profile import build_candidate_profile
    from src.services.job_matching import match_requirement

    requirement = {"skill": "ETL/ELT", "required": True}
    profile = build_candidate_profile(
        "Teknisk: etl, elt og SQL", [requirement["skill"]]
    )

    assert match_requirement(requirement, profile)["status"] == "matched"


def test_match_requirement_composite_with_missing_part_stays_partial():
    from src.services.candidate_profile import build_candidate_profile
    from src.services.job_matching import match_requirement

    requirement = {"skill": "ETL/ELT", "required": True}
    profile = build_candidate_profile(
        "Teknisk: ETL og SQL", [requirement["skill"]]
    )

    assert match_requirement(requirement, profile)["status"] == "partial"


@pytest.mark.parametrize(
    ("skill", "expected"),
    [
        ("ETL/ELT", ["ETL", "ELT"]),
        ("C#/.NET", ["C#", ".NET"]),
        ("ASP.NET/C#", ["ASP.NET", "C#"]),
        ("CI/CD", ["CI/CD"]),
        ("testing og CI/CD", ["testing", "CI/CD"]),
        ("Power BI", ["Power BI"]),
        ("Azure Functions", ["Azure Functions"]),
        ("SQL og Python", ["SQL", "Python"]),
        ("SQL and Python", ["SQL", "Python"]),
        (
            "SQL, datamodeller og dataflyt",
            ["SQL", "datamodeller", "dataflyt"],
        ),
    ],
)
def test_split_compound_skill_edge_cases(skill, expected):
    from src.services.candidate_profile import split_compound_skill

    assert split_compound_skill(skill) == expected


@pytest.mark.parametrize(
    ("skill", "cv_text", "expected"),
    [
        ("CI/CD", "Teknisk: CI, Git", "unknown"),
        ("CI/CD", "Teknisk: CI/CD, Git", "matched"),
        ("SQL and Python", "Teknisk: SQL, Python", "matched"),
        ("SQL and Python", "Teknisk: SQL", "partial"),
        ("C#/.NET", "Teknisk: C#", "partial"),
        ("ASP.NET/C#", "Teknisk: ASP.NET", "partial"),
        ("Azure Functions", "Teknisk: Azure", "unknown"),
        ("Power BI", "Teknisk: Power BI", "matched"),
    ],
)
def test_match_requirement_compound_edge_cases(skill, cv_text, expected):
    from src.services.candidate_profile import build_candidate_profile
    from src.services.job_matching import match_requirement

    profile = build_candidate_profile(cv_text, [skill])

    assert (
        match_requirement({"skill": skill, "required": True}, profile)[
            "status"
        ]
        == expected
    )


def _comparison_db(tmp_path, rows):
    import sqlite3

    db_path = tmp_path / "jobs.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE Jobs (
                JobID INTEGER PRIMARY KEY AUTOINCREMENT,
                Position TEXT NOT NULL,
                CompanyName TEXT NOT NULL,
                Location TEXT,
                Deadline DATE,
                JobURL TEXT,
                Applied INTEGER DEFAULT 0,
                Status TEXT DEFAULT 'Vurderes',
                DateApplied DATE,
                Notes TEXT,
                Priority TEXT
            )
            """
        )
        connection.executemany(
            "INSERT INTO Jobs (JobID, Position, CompanyName, JobURL, "
            "Applied, Status) VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
    return db_path


_COMPARISON_ROWS = [
    (1000001, 'Synthetic Application Administrator', 'Synthetic Employer A',
     'https://example.invalid/job/1', 1, "Søkt"),
    (1000002, 'Synthetic IT Adviser', 'Synthetic Employer B',
     'https://example.invalid/job/2', 0, "Vurderes"),
    (1000003, 'Synthetic Data Analyst', 'Synthetic Employer C',
     'https://example.invalid/job/3', 0, "Utløpt"),
    (1000004, 'Synthetic Systems Administrator', 'Synthetic Employer D',
     'https://example.invalid/job/4', 1, "Søkt"),
]


def test_comparison_fixtures_use_synthetic_jobs():
    from urllib.parse import urlparse

    for job_id, position, company, url, _, _ in _COMPARISON_ROWS:
        assert job_id >= 1_000_000
        assert position.startswith("Synthetic ")
        assert company.startswith("Synthetic ")
        assert urlparse(url).hostname == "example.invalid"


def _compare(tmp_path, job_ad):
    from src.services.job_comparison import compare_job_ad_with_database

    return compare_job_ad_with_database(
        _comparison_db(tmp_path, _COMPARISON_ROWS), job_ad
    )


def test_compare_new_advertisement_is_proposed_for_registration(tmp_path):
    result = _compare(
        tmp_path,
        {
            "url": "https://example.invalid/job/new",
            "company": "Synthetic Employer New",
            "position": "Synthetic Integration Developer",
        },
    )

    assert result["status"] == "new"
    assert result["job_id"] is None
    assert result["registration_proposal"]["requires_approval"] is True


def test_compare_applied_job_is_not_recommended_again(tmp_path):
    result = _compare(
        tmp_path,
        {
            "url": 'https://example.invalid/job/1',
            "company": 'Synthetic Employer A',
            "position": 'Synthetic Application Administrator',
        },
    )

    assert result["status"] == "already_applied"
    assert result["job_id"] == 1000001
    assert result["match_type"] == "url"
    assert str(_COMPARISON_ROWS[0][0]) in result["explanation"]


def test_compare_existing_unapplied_job_keeps_job_id(tmp_path):
    result = _compare(
        tmp_path,
        {
            "url": 'https://example.invalid/job/2',
            "company": 'Synthetic Employer B',
            "position": 'Synthetic IT Adviser',
        },
    )

    assert result["status"] == "existing"
    assert result["job_id"] == 1000002


def test_compare_expired_job_is_reported_as_expired(tmp_path):
    result = _compare(
        tmp_path,
        {
            "url": 'https://example.invalid/job/3',
            "company": 'Synthetic Employer C',
            "position": 'Synthetic Data Analyst',
        },
    )

    assert result["status"] == "expired"
    assert result["job_id"] == 1000003


def test_compare_same_company_and_title_under_new_url_needs_confirmation(
    tmp_path,
):
    result = _compare(
        tmp_path,
        {
            "url": "https://www.finn.no/job/ad/999",
            "company": 'Synthetic Employer D',
            "position": 'Synthetic Systems Administrator',
        },
    )

    assert result["status"] == "already_applied"
    assert result["job_id"] == 1000004
    assert result["match_type"] == "company_position"
    assert result["requires_confirmation"] is True


def test_compare_possible_repost_requires_confirmation(tmp_path):
    result = _compare(
        tmp_path,
        {
            "url": "https://www.finn.no/job/ad/999",
            "company": 'Synthetic Employer D',
            "position": 'Synthetic Systems Administrators',
        },
    )

    assert result["status"] == "possible_repost"
    assert result["previous_job_id"] == 1000004
    assert result["requires_confirmation"] is True
    assert str(_COMPARISON_ROWS[3][0]) in result["explanation"]


def test_compare_different_position_at_same_company_is_new(tmp_path):
    result = _compare(
        tmp_path,
        {
            "url": "https://www.finn.no/job/ad/5",
            "company": 'Synthetic Employer A',
            "position": "Integrasjonsutvikler",
        },
    )

    assert result["status"] == "new"


def test_compare_handles_missing_metadata(tmp_path):
    from src.services.job_comparison import compare_job_ad_with_database

    db_path = _comparison_db(tmp_path, _COMPARISON_ROWS)

    result = compare_job_ad_with_database(
        db_path, {"url": 'https://example.invalid/job/2'}
    )

    assert result["status"] == "existing"
    assert result["job_id"] == 1000002

    unknown = compare_job_ad_with_database(db_path, {"url": None})

    assert unknown["status"] == "incomplete"
    assert unknown["requires_confirmation"] is True


def test_compare_is_read_only(tmp_path):
    import sqlite3

    db_path = _comparison_db(tmp_path, _COMPARISON_ROWS)
    before = db_path.read_bytes()

    from src.services.job_comparison import compare_job_ad_with_database

    compare_job_ad_with_database(
        db_path,
        {
            "url": "https://www.finn.no/job/ad/new",
            "company": "X",
            "position": "Y",
        },
    )

    assert db_path.read_bytes() == before

    with pytest.raises(sqlite3.OperationalError):
        compare_job_ad_with_database(
            tmp_path / "missing.db", {"url": "https://x"}
        )

    assert not (tmp_path / "missing.db").exists()


def test_evaluate_job_ad_tolerates_missing_company_and_position(tmp_path):
    from src.services.job_evaluation import evaluate_job_ad

    db_path = _comparison_db(tmp_path, _COMPARISON_ROWS)

    result = evaluate_job_ad(
        {"url": "https://www.finn.no/job/ad/new"}, db_path
    )

    assert result["duplicate"] is False


# ---- Phase 2: Entur commute ----

import datetime as _dt

_ENTUR_TODAY = _dt.date(2026, 3, 4)  # onsdag; frist torsdag 2026-03-05 08:00


class _FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, headers, params=None, json_body=None, timeout=10.0):
        self.calls.append((method, url, headers, params, json_body))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _geo_ok():
    return (200, {}, {"features": [{"geometry": {"coordinates": [10.75, 59.91]}}]})


def _pattern(duration_min, walk_min=5, transit_legs=1, end="2026-03-05T07:50:00+01:00"):
    legs = [{"mode": "foot", "duration": walk_min * 60}]
    legs += [{"mode": "bus", "duration": 600} for _ in range(transit_legs)]
    return {"duration": duration_min * 60, "expectedEndTime": end, "legs": legs}


def _trip(*patterns):
    return (200, {}, {"data": {"trip": {"tripPatterns": list(patterns)}}})


def _provider(responses, **kwargs):
    from src.services.commute import EnturCommuteProvider

    transport = _FakeTransport(responses)
    kwargs.setdefault("sleep", lambda seconds: None)
    kwargs.setdefault("home_access_minutes", 0)
    provider = EnturCommuteProvider(
        "NSR:StopPlace:1234", "test-jobagent", transport=transport, **kwargs
    )
    return provider, transport


def test_entur_selects_fastest_valid_journey_before_deadline():
    provider, transport = _provider(
        [
            _geo_ok(),
            _trip(
                _pattern(50),
                _pattern(40),
                _pattern(30, end="2026-03-05T08:10:00+01:00"),
            ),
        ]
    )

    result = provider.lookup("Oslo", today=_ENTUR_TODAY)

    assert result.status == "ok"
    assert result.commute_minutes == 40
    assert result.walk_minutes == 5
    assert result.transfers == 0
    assert transport.calls[0][2]["ET-Client-Name"] == "test-jobagent"
    assert transport.calls[1][4]["variables"]["dateTime"].startswith(
        "2026-03-05T08:00:00"
    )


def test_entur_deadline_skips_weekend():
    from src.services.commute import next_arrival_deadline

    friday = _dt.date(2026, 3, 6)

    assert next_arrival_deadline(friday).date() == _dt.date(2026, 3, 9)


@pytest.mark.parametrize("destination", [None, "", "   "])
def test_entur_missing_destination_makes_no_request(destination):
    provider, transport = _provider([])

    result = provider.lookup(destination, today=_ENTUR_TODAY)

    assert result.status == "no_destination"
    assert result.commute_minutes is None
    assert transport.calls == []


def test_entur_failed_geocoding():
    provider, _ = _provider([(200, {}, {"features": []})])

    result = provider.lookup("Ukjentstedet", today=_ENTUR_TODAY)

    assert result.status == "geocoding_failed"
    assert result.commute_minutes is None


def test_entur_no_journeys():
    provider, _ = _provider([_geo_ok(), _trip()])

    result = provider.lookup("Oslo", today=_ENTUR_TODAY)

    assert result.status == "no_journey"
    assert result.commute_minutes is None


def test_entur_excessive_walking_is_rejected():
    provider, _ = _provider([_geo_ok(), _trip(_pattern(30, walk_min=16))])

    result = provider.lookup("Oslo", today=_ENTUR_TODAY)

    assert result.status == "excessive_walking"
    assert result.commute_minutes is None


def test_entur_excessive_transfers_is_rejected_but_two_allowed():
    provider, _ = _provider([_geo_ok(), _trip(_pattern(30, transit_legs=4))])
    assert provider.lookup("Oslo", today=_ENTUR_TODAY).status == "excessive_transfers"

    provider, _ = _provider([_geo_ok(), _trip(_pattern(30, transit_legs=3))])
    result = provider.lookup("Oslo", today=_ENTUR_TODAY)
    assert result.status == "ok"
    assert result.transfers == 2


def test_entur_timeout_retries_then_gives_unknown():
    from src.services.commute import TransportTimeout

    provider, transport = _provider(
        [TransportTimeout(), TransportTimeout(), TransportTimeout()]
    )

    result = provider.lookup("Oslo", today=_ENTUR_TODAY)

    assert result.status == "timeout"
    assert result.commute_minutes is None
    assert len(transport.calls) == 3


def test_entur_timeout_then_success():
    from src.services.commute import TransportTimeout

    provider, _ = _provider(
        [TransportTimeout(), _geo_ok(), _trip(_pattern(35))]
    )

    assert provider.lookup("Oslo", today=_ENTUR_TODAY).commute_minutes == 35


def test_entur_quota_rate_limit_is_not_retried():
    provider, transport = _provider([(429, {"Retry-After": "5"}, None)])

    result = provider.lookup("Oslo", today=_ENTUR_TODAY)

    assert result.status == "rate_limited"
    assert len(transport.calls) == 1


def test_entur_spike_arrest_retries_honoring_retry_after():
    delays = []
    provider, _ = _provider(
        [
            (429, {"Spike-Allowed": "2", "Retry-After": "3"}, None),
            _geo_ok(),
            _trip(_pattern(35)),
        ],
        sleep=delays.append,
    )

    result = provider.lookup("Oslo", today=_ENTUR_TODAY)

    assert result.status == "ok"
    assert delays == [3.0]


def test_entur_cache_hit_avoids_requests_and_persists(tmp_path):
    cache = tmp_path / "commute_cache.json"
    provider, transport = _provider(
        [_geo_ok(), _trip(_pattern(35))], cache_path=cache
    )
    provider.lookup("Oslo", today=_ENTUR_TODAY)
    provider.lookup("oslo", today=_ENTUR_TODAY)
    assert len(transport.calls) == 2

    second, transport2 = _provider([], cache_path=cache)
    assert second.lookup("Oslo", today=_ENTUR_TODAY).commute_minutes == 35
    assert transport2.calls == []
    assert "1234" not in cache.read_text(encoding="utf-8")


def test_entur_transient_failures_are_not_cached():
    provider, transport = _provider(
        [(429, {}, None), _geo_ok(), _trip(_pattern(35))]
    )

    assert provider.lookup("Oslo", today=_ENTUR_TODAY).status == "rate_limited"
    assert provider.lookup("Oslo", today=_ENTUR_TODAY).status == "ok"


def test_entur_does_not_log_origin(caplog):
    import logging

    provider, _ = _provider([_geo_ok(), _trip(_pattern(35))])

    with caplog.at_level(logging.DEBUG):
        result = provider.lookup("Oslo", today=_ENTUR_TODAY)

    assert "1234" not in caplog.text
    assert "1234" not in str(result.to_dict())


def test_entur_rejects_invalid_configuration():
    from src.services.commute import EnturCommuteProvider, commute_provider_from_env

    with pytest.raises(ValueError):
        EnturCommuteProvider("Storgata 1", "test-jobagent")
    with pytest.raises(ValueError):
        EnturCommuteProvider("NSR:StopPlace:1", "Bad Name")
    assert commute_provider_from_env({}) is None
    assert commute_provider_from_env({"JOB_AGENT_HOME_STOP_ID": "NSR:StopPlace:1"}) is None


class _StubCommuteProvider:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def lookup(self, destination, today=None):
        self.calls.append((destination, today))
        return self.result


def _commute_job_ad():
    return {
        "url": "https://www.finn.no/job/ad/777",
        "location": "Oslo",
        "hybrid": "2 dager hjemmekontor",
    }


def test_evaluate_job_ad_uses_verified_commute_within_limit(tmp_path):
    from src.services.commute import CommuteResult
    from src.services.job_evaluation import evaluate_job_ad

    provider = _StubCommuteProvider(CommuteResult("ok", "verified journey", 40, 5, 1))

    result = evaluate_job_ad(
        _commute_job_ad(), _empty_jobs_db(tmp_path),
        today=_ENTUR_TODAY, commute_provider=provider,
    )

    assert result["commute"] == 10
    assert result["commute_info"]["hybrid"] == "2 dager hjemmekontor"
    assert provider.calls == [("Oslo", _ENTUR_TODAY)]


def test_evaluate_job_ad_keeps_commute_unknown_without_journey(tmp_path):
    from src.services.commute import unknown_result
    from src.services.job_evaluation import evaluate_job_ad

    provider = _StubCommuteProvider(unknown_result("no_journey", "none"))

    result = evaluate_job_ad(
        _commute_job_ad(), _empty_jobs_db(tmp_path), commute_provider=provider
    )

    assert result["commute"] is None
    assert result["commute_info"]["status"] == "no_journey"


def test_evaluate_job_ad_poor_commute_scores_zero(tmp_path):
    from src.services.commute import CommuteResult
    from src.services.job_evaluation import evaluate_job_ad

    provider = _StubCommuteProvider(CommuteResult("ok", "verified journey", 90, 5, 1))

    result = evaluate_job_ad(
        _commute_job_ad(), _empty_jobs_db(tmp_path), commute_provider=provider
    )

    assert result["commute"] == 0


def test_evaluate_job_ad_without_provider_is_unchanged(tmp_path):
    from src.services.job_evaluation import evaluate_job_ad

    result = evaluate_job_ad(_commute_job_ad(), _empty_jobs_db(tmp_path))

    assert "commute_info" not in result
    assert result["commute"] is None


def test_diagnostic_separates_unknown_and_poor_inputs(tmp_path):
    from src.services.job_evaluation import evaluate_job_ad

    result = evaluate_job_ad(
        {
            "url": "https://www.finn.no/job/ad/778",
            "position": "Synthetic Analyst",
            "company": "Synthetic Employer AS",
            "commute_minutes": 90,
        },
        _empty_jobs_db(tmp_path),
        candidate_profile={"skills": {}},
    )

    diagnostic = result["recommendation_diagnostic"]
    assert diagnostic["reason"] == "insufficient_known_weight"
    assert "commute" in diagnostic["poor_inputs"]
    assert "deadline_priority" in diagnostic["unknown_inputs"]
    assert "commute" not in diagnostic["unknown_inputs"]


def _geo_many(*points):
    return (
        200,
        {},
        {"features": [{"geometry": {"coordinates": [lon, lat]}} for lon, lat in points]},
    )


def test_entur_cache_is_isolated_per_origin_stop(tmp_path):
    from src.services.commute import EnturCommuteProvider

    cache = tmp_path / "cache.json"
    first, _ = _provider([_geo_ok(), _trip(_pattern(35))], cache_path=cache)
    first.lookup("Oslo", today=_ENTUR_TODAY)

    transport = _FakeTransport([_geo_ok(), _trip(_pattern(50))])
    other = EnturCommuteProvider(
        "NSR:StopPlace:9999", "test-jobagent", transport=transport,
        cache_path=cache, home_access_minutes=0,
    )

    assert other.lookup("Oslo", today=_ENTUR_TODAY).commute_minutes == 50
    assert len(transport.calls) == 2


@pytest.mark.parametrize(
    "overrides",
    [{"max_walk_minutes": 10}, {"max_transfers": 1}, {"home_access_minutes": 3}],
)
def test_entur_cache_is_isolated_per_configuration(tmp_path, overrides):
    cache = tmp_path / "cache.json"
    first, _ = _provider([_geo_ok(), _trip(_pattern(35))], cache_path=cache)
    first.lookup("Oslo", today=_ENTUR_TODAY)

    second, transport = _provider(
        [_geo_ok(), _trip(_pattern(35))], cache_path=cache, **overrides
    )
    second.lookup("Oslo", today=_ENTUR_TODAY)

    assert len(transport.calls) == 2


def test_entur_cache_is_isolated_per_travel_date():
    provider, transport = _provider(
        [_geo_ok(), _trip(_pattern(35)), _geo_ok(), _trip(_pattern(35))]
    )

    provider.lookup("Oslo", today=_ENTUR_TODAY)
    provider.lookup("Oslo", today=_ENTUR_TODAY + _dt.timedelta(days=1))

    assert len(transport.calls) == 4


def test_entur_cache_is_isolated_per_arrival_time(tmp_path):
    from src.services import commute

    provider, transport = _provider(
        [_geo_ok(), _trip(_pattern(35)), _geo_ok(), _trip(_pattern(35))]
    )
    provider.lookup("Oslo", today=_ENTUR_TODAY)

    original = commute.next_arrival_deadline
    commute.next_arrival_deadline = lambda today: original(today, arrival_hour=9)
    try:
        provider.lookup("Oslo", today=_ENTUR_TODAY)
    finally:
        commute.next_arrival_deadline = original

    assert len(transport.calls) == 4


def test_entur_distant_geocoding_candidates_are_ambiguous():
    provider, transport = _provider(
        [_geo_many((10.75, 59.91), (5.32, 60.39)), ]
    )

    result = provider.lookup("Bjørkelangen", today=_ENTUR_TODAY)

    assert result.status == "ambiguous_destination"
    assert result.commute_minutes is None
    assert len(transport.calls) == 1


def test_entur_nearby_geocoding_candidates_are_accepted():
    provider, _ = _provider(
        [_geo_many((10.75, 59.91), (10.76, 59.915)), _trip(_pattern(35))]
    )

    assert provider.lookup("Oslo", today=_ENTUR_TODAY).commute_minutes == 35


@pytest.mark.parametrize(
    "destination", ["Oslo/Drammen", "Oslo og Asker", "Drammen eller Oslo"]
)
def test_entur_compound_destination_is_ambiguous_without_requests(destination):
    provider, transport = _provider([])

    result = provider.lookup(destination, today=_ENTUR_TODAY)

    assert result.status == "ambiguous_destination"
    assert result.commute_minutes is None
    assert transport.calls == []


def test_entur_without_home_access_is_not_door_to_door():
    provider, _ = _provider(
        [_geo_ok(), _trip(_pattern(35))], home_access_minutes=None
    )

    result = provider.lookup("Oslo", today=_ENTUR_TODAY)

    assert result.status == "door_to_door_unknown"
    assert result.commute_minutes is None
    assert result.stop_to_destination_minutes == 35


def test_entur_door_to_door_adds_home_access_and_walking():
    provider, _ = _provider(
        [_geo_ok(), _trip(_pattern(35, walk_min=5))], home_access_minutes=8
    )

    result = provider.lookup("Oslo", today=_ENTUR_TODAY)

    assert result.status == "ok"
    assert result.commute_minutes == 43
    assert result.stop_to_destination_minutes == 35
    assert result.walk_minutes == 13


def test_entur_home_access_counts_toward_walking_limit():
    provider, _ = _provider(
        [_geo_ok(), _trip(_pattern(35, walk_min=10))], home_access_minutes=8
    )

    assert provider.lookup("Oslo", today=_ENTUR_TODAY).status == "excessive_walking"


def _multi(farmen_responses, nedre_responses, **kwargs):
    from src.services.commute import EnturCommuteProvider, MultiOriginCommuteProvider

    transports = [_FakeTransport(farmen_responses), _FakeTransport(nedre_responses)]
    providers = [
        EnturCommuteProvider(
            "NSR:StopPlace:17201", "test-jobagent", transport=transports[0],
            home_access_minutes=5, sleep=lambda s: None, label="Farmen", **kwargs,
        ),
        EnturCommuteProvider(
            "NSR:StopPlace:17248", "test-jobagent", transport=transports[1],
            home_access_minutes=10, sleep=lambda s: None, label="Farmen nedre", **kwargs,
        ),
    ]
    return MultiOriginCommuteProvider(providers), transports


def test_multi_origin_selects_fastest_total_including_home_access():
    provider, transports = _multi(
        [_geo_ok(), _trip(_pattern(40, walk_min=3))],
        [_geo_ok(), _trip(_pattern(33, walk_min=3))],
    )

    result = provider.lookup("Oslo", today=_ENTUR_TODAY)

    assert result.status == "ok"
    assert result.commute_minutes == 43  # Farmen 40+5 = 45, nedre 33+10 = 43
    assert result.origin_label == "Farmen nedre"
    assert result.walk_minutes == 13
    assert len(transports[0].calls) == 2 and len(transports[1].calls) == 2


def test_multi_origin_falls_back_when_one_origin_has_no_journey():
    provider, _ = _multi(
        [_geo_ok(), _trip()],
        [_geo_ok(), _trip(_pattern(30, walk_min=3))],
    )

    result = provider.lookup("Oslo", today=_ENTUR_TODAY)

    assert result.commute_minutes == 40
    assert result.origin_label == "Farmen nedre"
    assert "Farmen: no_journey" in result.reason


def test_multi_origin_reports_walking_exclusion_for_one_origin():
    provider, _ = _multi(
        [_geo_ok(), _trip(_pattern(40, walk_min=3))],
        [_geo_ok(), _trip(_pattern(20, walk_min=8))],
    )

    result = provider.lookup("Oslo", today=_ENTUR_TODAY)

    assert result.commute_minutes == 45
    assert result.origin_label == "Farmen"
    assert "Farmen nedre: excessive_walking" in result.reason


def test_multi_origin_all_excluded_by_walking_reports_excessive_walking():
    provider, _ = _multi(
        [_geo_ok(), _trip(_pattern(40, walk_min=11))],
        [_geo_ok(), _trip(_pattern(20, walk_min=8))],
    )

    result = provider.lookup("Oslo", today=_ENTUR_TODAY)

    assert result.status == "excessive_walking"
    assert result.commute_minutes is None


def test_multi_origin_all_unavailable_keeps_commute_none():
    from src.services.commute import TransportTimeout

    provider, _ = _multi(
        [TransportTimeout()] * 3,
        [(200, {}, {"features": []})],
    )

    result = provider.lookup("Oslo", today=_ENTUR_TODAY)

    assert result.commute_minutes is None
    assert result.status in {"timeout", "geocoding_failed"}


def test_multi_origin_over_threshold_still_scores_zero(tmp_path):
    provider, _ = _multi(
        [_geo_ok(), _trip(_pattern(70, walk_min=3))],
        [_geo_ok(), _trip(_pattern(65, walk_min=3))],
    )

    from src.services.job_evaluation import evaluate_job_ad

    evaluation = evaluate_job_ad(
        _commute_job_ad(), _empty_jobs_db(tmp_path), commute_provider=provider
    )

    assert evaluation["commute_info"]["commute_minutes"] == 75
    assert evaluation["commute"] == 0


def test_multi_origin_results_do_not_expose_stop_ids(tmp_path):
    cache = tmp_path / "cache.json"
    provider, _ = _multi(
        [_geo_ok(), _trip(_pattern(40, walk_min=3))],
        [_geo_ok(), _trip(_pattern(33, walk_min=3))],
        cache_path=cache,
    )

    result = provider.lookup("Oslo", today=_ENTUR_TODAY)

    assert "17201" not in str(result.to_dict())
    assert "17248" not in str(result.to_dict())
    assert "1720" not in cache.read_text(encoding="utf-8")


def test_commute_provider_from_env_builds_two_origins():
    from src.services.commute import MultiOriginCommuteProvider, commute_provider_from_env

    provider = commute_provider_from_env(
        {
            "ENTUR_CLIENT_NAME": "test-jobagent",
            "JOB_AGENT_COMMUTE_ORIGINS": (
                "Farmen=NSR:StopPlace:17201@5,Farmen nedre=NSR:StopPlace:17248@10"
            ),
        }
    )

    assert isinstance(provider, MultiOriginCommuteProvider)
    assert [p._label for p in provider._providers] == ["Farmen", "Farmen nedre"]
    assert [p._home_access for p in provider._providers] == [5, 10]


@pytest.mark.parametrize(
    "origins",
    ["Farmen=NSR:StopPlace:17201", "Farmen=Storgata 1@5", "Farmen=NSR:StopPlace:1@x"],
)
def test_commute_provider_from_env_rejects_malformed_origins(origins):
    from src.services.commute import commute_provider_from_env

    with pytest.raises(ValueError):
        commute_provider_from_env(
            {"ENTUR_CLIENT_NAME": "test-jobagent", "JOB_AGENT_COMMUTE_ORIGINS": origins}
        )


def _place_ok(stop_id="NSR:StopPlace:59872"):
    return (
        200,
        {},
        {
            "features": [
                {
                    "properties": {"id": stop_id},
                    "geometry": {"coordinates": [10.753051, 59.910357]},
                }
            ]
        },
    )


def test_destination_stop_id_is_verified_and_skips_geocoding():
    provider, transport = _provider([_place_ok(), _trip(_pattern(35))])

    result = provider.lookup("NSR:StopPlace:59872", today=_ENTUR_TODAY)

    assert result.status == "ok"
    assert result.commute_minutes == 35
    assert [call[1] for call in transport.calls][0].endswith("/geocoder/v3/place")
    assert transport.calls[0][3] == {"ids": "NSR:StopPlace:59872"}
    assert all("autocomplete" not in call[1] for call in transport.calls)
    assert transport.calls[1][4]["variables"]["lat"] == 59.910357
    assert transport.calls[1][4]["variables"]["dateTime"].startswith(
        "2026-03-05T08:00:00"
    )


@pytest.mark.parametrize(
    "destination",
    ["NSR:StopPlace:", "NSR:StopPlace:abc", "NSR:Quay:123", "NSR:Foo:1", "nsr:x"],
)
def test_invalid_destination_stop_id_is_rejected_without_requests(destination):
    provider, transport = _provider([])

    result = provider.lookup(destination, today=_ENTUR_TODAY)

    assert result.status == "invalid_destination_stop"
    assert result.commute_minutes is None
    assert transport.calls == []


@pytest.mark.parametrize(
    "response",
    [
        (200, {}, {"features": []}),
        _place_ok("NSR:StopPlace:1"),
        (200, {}, {"features": [{"properties": {"id": "NSR:StopPlace:59872"}}]}),
    ],
)
def test_nonexistent_destination_stop_is_rejected_without_journey_request(response):
    provider, transport = _provider([response])

    result = provider.lookup("NSR:StopPlace:59872", today=_ENTUR_TODAY)

    assert result.status == "destination_stop_not_found"
    assert result.commute_minutes is None
    assert len(transport.calls) == 1


def test_destination_place_api_failure_keeps_commute_unknown():
    provider, transport = _provider([(500, {}, None), (500, {}, None), (500, {}, None)])

    result = provider.lookup("NSR:StopPlace:59872", today=_ENTUR_TODAY)

    assert result.status == "error"
    assert result.commute_minutes is None
    assert all("journey-planner" not in call[1] for call in transport.calls)


def test_destination_stop_cache_is_isolated_per_origin(tmp_path):
    cache = tmp_path / "cache.json"
    first, _ = _provider([_place_ok(), _trip(_pattern(35))], cache_path=cache)
    first.lookup("NSR:StopPlace:59872", today=_ENTUR_TODAY)

    again, transport = _provider([], cache_path=cache)
    assert again.lookup("NSR:StopPlace:59872", today=_ENTUR_TODAY).commute_minutes == 35
    assert transport.calls == []
    assert "1234" not in cache.read_text(encoding="utf-8")


def test_free_text_destination_still_uses_geocoding_and_ambiguity_check():
    provider, transport = _provider(
        [_geo_many((10.75, 59.91), (5.32, 60.39))]
    )

    result = provider.lookup("Oslo S", today=_ENTUR_TODAY)

    assert result.status == "ambiguous_destination"
    assert "autocomplete" in transport.calls[0][1]


def test_multi_origin_with_verified_destination_stop_selects_fastest():
    provider, transports = _multi(
        [_place_ok(), _trip(_pattern(40, walk_min=3))],
        [_place_ok(), _trip(_pattern(33, walk_min=3))],
    )

    result = provider.lookup("NSR:StopPlace:59872", today=_ENTUR_TODAY)

    assert result.commute_minutes == 43
    assert result.origin_label == "Farmen nedre"
    assert all(
        "autocomplete" not in call[1]
        for transport in transports
        for call in transport.calls
    )


_COMMUTE_SNAPSHOT = (
    "Stilling: BI-konsulent\n"
    "Arbeidsgiver: Eksempel AS\n"
    "Sted: Drammen\n"
)


def _commute_workflow_db(tmp_path):
    import sqlite3

    path = tmp_path / "jobs.db"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, Position TEXT NOT NULL, "
            "CompanyName TEXT NOT NULL, Deadline DATE, JobURL TEXT, "
            "Applied INTEGER DEFAULT 0, Status TEXT DEFAULT 'Vurderes', "
            "Notes TEXT, Priority TEXT)"
        )
    return path


async def _run_commute_workflow(tmp_path, provider, snapshot=_COMMUTE_SNAPSHOT, db_path=None):
    from src.job_agent import evaluate_job_candidate, run_daily_job_workflow
    from src.services.ego_browser import EgoBrowserReadResult

    class Reader:
        async def read_page(self, url, **kwargs):
            return EgoBrowserReadResult(
                task_space_id=1, page="p", title="t", url=url, snapshot=snapshot
            )

    async def evaluate(candidate, page_reader, db_path, candidate_profile=None, **kwargs):
        result = await evaluate_job_candidate(
            candidate, page_reader, db_path, candidate_profile, **kwargs
        )
        result["recommendation"] = "VURDER"
        result["job_score"] = 70
        return result

    db_path = db_path or _commute_workflow_db(tmp_path)

    return await run_daily_job_workflow(
        today=_ENTUR_TODAY,
        db_path=db_path,
        search_service=object(),
        page_reader=Reader(),
        discover_candidates_func=lambda *a, **k: [
            {"title": "BI", "url": "https://www.finn.no/job/ad/1001"}
        ],
        evaluate_candidate_func=evaluate,
        load_previous_jobs_func=lambda p: [],
        persist_candidate_func=None,
        verify_action_queue_job_func=None,
        commute_provider=provider,
    )


def _report(result):
    from src.job_agent import format_daily_job_recommendations

    return format_daily_job_recommendations(result["recommendations"])


@pytest.mark.anyio
async def test_workflow_reports_verified_commute_without_origin_ids(tmp_path):
    import hashlib
    from src.services.commute import CommuteResult

    provider = _StubCommuteProvider(
        CommuteResult("ok", "verified journey", 62, 13, 0, 57, "Farmen", "07:26")
    )
    db_file = _commute_workflow_db(tmp_path)
    before = hashlib.sha256(db_file.read_bytes()).hexdigest()

    result = await _run_commute_workflow(tmp_path, provider, db_path=db_file)
    report = _report(result)

    assert provider.calls[0][0] == "Drammen"
    assert "PENDLING: verifisert 62 min" in report
    assert "gange 13 min" in report
    assert "bytter 0" in report
    assert "ankomst 07:26" in report
    assert "fra Farmen" in report
    assert "NSR:" not in report and "17201" not in report
    assert result["created_count"] == 0
    assert hashlib.sha256(db_file.read_bytes()).hexdigest() == before


@pytest.mark.anyio
async def test_workflow_without_provider_has_no_commute_line(tmp_path):
    result = await _run_commute_workflow(tmp_path, None)

    assert "PENDLING" not in _report(result)


@pytest.mark.anyio
async def test_workflow_ambiguous_destination_keeps_commute_unknown(tmp_path):
    provider, transport = _provider([_geo_many((10.75, 59.91), (5.32, 60.39))])

    result = await _run_commute_workflow(tmp_path, provider)
    evaluation = result["evaluated_candidates"][0]["evaluation"]

    assert evaluation["verified"] is True
    assert evaluation["commute"] is None
    assert evaluation["commute_info"]["commute_minutes"] is None
    assert evaluation["commute_info"]["status"] == "ambiguous_destination"
    assert "PENDLING: ukjent" in _report(result)
    assert len(transport.calls) == 1


@pytest.mark.anyio
async def test_workflow_missing_location_makes_no_entur_request(tmp_path):
    provider, transport = _provider([])

    result = await _run_commute_workflow(
        tmp_path, provider,
        snapshot="Stilling: BI-konsulent\nArbeidsgiver: Eksempel AS\n",
    )
    evaluation = result["evaluated_candidates"][0]["evaluation"]

    assert evaluation["commute_info"]["status"] == "no_destination"
    assert evaluation["commute_info"]["commute_minutes"] is None
    assert transport.calls == []


@pytest.mark.anyio
async def test_workflow_continues_when_commute_provider_raises(tmp_path):
    class Exploding:
        def lookup(self, destination, today=None):
            raise RuntimeError("boom 17201")

    result = await _run_commute_workflow(tmp_path, Exploding())
    evaluation = result["evaluated_candidates"][0]["evaluation"]

    assert evaluation["verified"] is True
    assert evaluation["commute_info"]["status"] == "error"
    assert evaluation["commute_info"]["commute_minutes"] is None
    assert "17201" not in str(evaluation["commute_info"])
    assert "technology_communication" in evaluation


def _failure_sequences():
    from src.services.commute import TransportTimeout

    return [
        ("rate_limited", [(429, {}, None)]),
        ("error", [(500, {}, None)] * 3),
        ("timeout", [TransportTimeout()] * 3),
        ("error", [(200, {}, "not json object")]),
        ("error", [_geo_ok(), (200, {}, {"unexpected": 1})]),
        ("no_journey", [_geo_ok(), _trip()]),
    ]


@pytest.mark.parametrize("status,responses", _failure_sequences())
def test_entur_failures_leave_commute_unknown_and_evaluation_intact(
    tmp_path, status, responses
):
    from src.services.job_evaluation import evaluate_job_ad

    provider, _ = _provider(responses)

    result = evaluate_job_ad(
        {"url": "https://www.finn.no/job/ad/9", "location": "Oslo"},
        _empty_jobs_db(tmp_path),
        today=_ENTUR_TODAY,
        commute_provider=provider,
    )

    assert result["commute_info"]["status"] == status
    assert result["commute_info"]["commute_minutes"] is None
    assert result["commute"] is None
    assert result["duplicate"] is False


def test_evaluate_job_ad_prefers_verified_destination_stop_id(tmp_path):
    from src.services.commute import CommuteResult
    from src.services.job_evaluation import evaluate_job_ad

    provider = _StubCommuteProvider(CommuteResult("ok", "v", 40, 5, 0))

    evaluate_job_ad(
        {
            "url": "https://www.finn.no/job/ad/9",
            "location": "Oslo",
            "destination_stop_id": "NSR:StopPlace:59872",
        },
        _empty_jobs_db(tmp_path),
        commute_provider=provider,
    )

    assert provider.calls[0][0] == "NSR:StopPlace:59872"


@pytest.mark.parametrize(
    "info,expected",
    [
        (
            {"status": "ok", "commute_minutes": 70, "walk_minutes": 5, "transfers": 1},
            "PENDLING: over grensen (70 min, maks 65 min)",
        ),
        (
            {"status": "ok", "commute_minutes": 65, "walk_minutes": 5, "transfers": 1},
            "PENDLING: verifisert 65 min",
        ),
        (
            {"status": "excessive_walking", "reason": "walk", "commute_minutes": None},
            "PENDLING: ukjent, for mye gange",
        ),
        (
            {"status": "excessive_transfers", "reason": "tr", "commute_minutes": None},
            "PENDLING: ukjent, for mange bytter",
        ),
        (
            {"status": "timeout", "reason": "request timed out", "commute_minutes": None},
            "PENDLING: ukjent (timeout: request timed out)",
        ),
    ],
)
def test_report_distinguishes_commute_outcomes(info, expected):
    from src.job_agent import format_commute_report_lines

    assert expected in format_commute_report_lines(info)[0]


def test_report_shows_hybrid_as_information_only():
    from src.job_agent import format_commute_report_lines

    lines = format_commute_report_lines(
        {"status": "ok", "commute_minutes": 40, "walk_minutes": 5,
         "transfers": 0, "hybrid": "2 dager hjemmekontor"}
    )

    assert "Hybrid (kun informasjon): 2 dager hjemmekontor" in lines


def test_report_handles_candidate_without_recommendation():
    from src.job_agent import format_daily_job_recommendations

    report = format_daily_job_recommendations(
        [{"source": "new_candidate", "action": None, "reason": None,
          "candidate": {"title": "T", "url": "https://x.no/1"}}]
    )

    assert "T" in report and "None" not in report


def test_commute_provider_is_disabled_unless_explicitly_enabled():
    from src.job_agent_startup_runner import create_commute_provider

    config = {
        "ENTUR_CLIENT_NAME": "test-jobagent",
        "JOB_AGENT_COMMUTE_ORIGINS": "Farmen=NSR:StopPlace:17201@5",
    }

    assert create_commute_provider({}) is None
    assert create_commute_provider(config) is None
    assert create_commute_provider({**config, "JOB_AGENT_COMMUTE_ENABLED": "false"}) is None
    assert create_commute_provider({**config, "JOB_AGENT_COMMUTE_ENABLED": "true"}) is not None
    assert create_commute_provider({"JOB_AGENT_COMMUTE_ENABLED": "true"}) is None


@pytest.mark.anyio
async def test_startup_runner_passes_commute_provider_only_when_configured():
    from src.job_agent_startup_runner import DailyJobStartupRunner

    class Runtime:
        db_path = "x.db"
        search_service = object()
        page_reader = object()

        async def readiness(self):
            return {"ready": True}

    captured = []

    async def workflow(**kwargs):
        captured.append(kwargs)

    await DailyJobStartupRunner(runtime=Runtime(), workflow_func=workflow).run()
    marker = object()
    await DailyJobStartupRunner(
        runtime=Runtime(), workflow_func=workflow, commute_provider=marker
    ).run()

    assert "commute_provider" not in captured[0]
    assert captured[1]["commute_provider"] is marker


def _empty_jobs_db(tmp_path):
    import sqlite3

    path = tmp_path / "jobs_commute.db"
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE Jobs (JobID INTEGER PRIMARY KEY, CompanyName TEXT, "
        "Position TEXT, JobURL TEXT, Status TEXT, DateApplied TEXT)"
    )
    connection.commit()
    connection.close()
    return str(path)


def _readonly_workflow_db(tmp_path):
    import sqlite3

    path = tmp_path / "jobs_readonly.db"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE jobs (JobID INTEGER PRIMARY KEY, Position TEXT NOT NULL, "
            "CompanyName TEXT NOT NULL, Location TEXT, Deadline DATE, JobURL TEXT, "
            "Applied INTEGER DEFAULT 0, Status TEXT DEFAULT 'Vurderes', "
            "Notes TEXT, Priority TEXT)"
        )
        connection.execute(
            "INSERT INTO jobs (JobID, Position, CompanyName, JobURL) "
            "VALUES (7, 'Eksisterende', 'Gammel AS', 'https://example.com/jobs/old')"
        )
    connection.close()
    return path


def _db_state(path):
    import hashlib
    import sqlite3

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with sqlite3.connect(path) as connection:
        ids = [r[0] for r in connection.execute("SELECT JobID FROM jobs ORDER BY JobID")]
    connection.close()
    return digest, ids


async def _run_readonly_workflow(db_path, **extra):
    from datetime import date

    from src.job_agent import run_daily_job_workflow

    candidate = {
        "title": "Systemforvalter",
        "url": "https://example.com/jobs/systemforvalter",
        "query": "systemforvalter Drammen",
    }

    def fake_search_jobs(profile, *, search_service, db_path, diagnostics=None):
        return [candidate]

    async def fake_evaluate(candidate, *, page_reader, db_path, candidate_profile):
        return {
            "duplicate": False,
            "continue_evaluation": True,
            "job_score": 85,
            "recommendation": "SØK",
            "job_ad": {
                "position": "Systemforvalter",
                "company": "Example AS",
                "location": "Drammen",
                "deadline": "2026-12-10",
                "url": candidate["url"],
            },
        }

    return await run_daily_job_workflow(
        today=date(2026, 12, 8),
        db_path=db_path,
        search_service=object(),
        page_reader=object(),
        search_jobs_func=fake_search_jobs,
        evaluate_candidate_func=fake_evaluate,
        verify_action_queue_job_func=None,
        **extra,
    )


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_workflow_default_does_not_write_database(tmp_path):
    db_path = _readonly_workflow_db(tmp_path)
    before = _db_state(db_path)

    result = await _run_readonly_workflow(db_path)

    assert _db_state(db_path) == before
    assert before[1] == [7]
    assert result["created_count"] == 0


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_workflow_dry_run_does_not_write_database(tmp_path):
    db_path = _readonly_workflow_db(tmp_path)
    before = _db_state(db_path)

    result = await _run_readonly_workflow(db_path, persist_candidate_func=None)

    assert _db_state(db_path) == before
    assert result["created_count"] == 0


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_workflow_generates_registration_proposal_requiring_approval(
    tmp_path,
):
    db_path = _readonly_workflow_db(tmp_path)

    result = await _run_readonly_workflow(db_path)

    assert result["registration_proposals"] == [
        {
            "action": "register_candidate",
            "position": "Systemforvalter",
            "company": "Example AS",
            "url": "https://example.com/jobs/systemforvalter",
            "requires_approval": True,
        }
    ]


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_workflow_never_executes_proposal_without_opt_in(tmp_path):
    import inspect

    from src.job_agent import run_daily_job_workflow

    assert (
        inspect.signature(run_daily_job_workflow)
        .parameters["persist_candidate_func"]
        .default
        is None
    )

    calls = []
    db_path = _readonly_workflow_db(tmp_path)
    await _run_readonly_workflow(db_path)
    assert calls == []


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_daily_workflow_explicit_opt_in_still_persists(tmp_path):
    from src.job_agent import add_job_candidate

    db_path = _readonly_workflow_db(tmp_path)

    result = await _run_readonly_workflow(
        db_path, persist_candidate_func=add_job_candidate
    )

    assert result["created_count"] == 1
    assert _db_state(db_path)[1] == [7, 8]


def test_format_report_lists_registration_proposals_with_unknowns():
    from src.job_agent import format_daily_job_recommendations

    proposals = [
        {
            "action": "register_candidate",
            "position": "Systemforvalter",
            "company": "Example AS",
            "url": "https://example.com/jobs/1",
            "requires_approval": True,
        },
        {
            "action": "register_candidate",
            "position": None,
            "company": None,
            "url": "https://example.com/jobs/2",
            "requires_approval": True,
        },
    ]

    result = format_daily_job_recommendations(
        [], registration_proposals=proposals
    )

    assert "FORSLAG TIL REGISTRERING" in result
    assert "Systemforvalter – Example AS" in result
    assert "Ukjent stilling – Ukjent arbeidsgiver" in result
    assert "https://example.com/jobs/1" in result
    assert "https://example.com/jobs/2" in result
    assert "register_candidate" in result
    assert "Krever godkjenning: ja" in result
    assert "None" not in result


def test_format_report_without_proposals_is_unchanged():
    from src.job_agent import format_daily_job_recommendations

    assert (
        format_daily_job_recommendations([], registration_proposals=[])
        == "Ingen jobber å prioritere i dag."
    )


@pytest.mark.anyio
@pytest.mark.usefixtures("verified_example_employer")
async def test_workflow_spy_confirms_no_write_function_is_called(
    tmp_path, monkeypatch
):
    import src.job_agent as job_agent

    calls = []

    def spy(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(job_agent, "add_job_candidate", spy)

    db_path = _readonly_workflow_db(tmp_path)
    before = _db_state(db_path)

    normal = await _run_readonly_workflow(db_path)
    dry = await _run_readonly_workflow(db_path, persist_candidate_func=None)

    assert calls == []
    assert _db_state(db_path) == before
    assert len(normal["registration_proposals"]) == 1
    assert len(dry["registration_proposals"]) == 1
