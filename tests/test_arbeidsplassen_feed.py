def test_arbeidsplassen_provider_normalizes_feed_line():
    from src.arbeidsplassen_feed import (
        ArbeidsplassenJobProvider,
    )

    feed_payload = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": "Arbeidsplassen",
        "home_page_url": "https://arbeidsplassen.nav.no",
        "feed_url": "https://example.test/api/v1/feed",
        "description": "Stillinger",
        "id": "feed-id",
        "items": [
            {
                "id": "entry-123",
                "url": (
                    "https://example.test/"
                    "api/v1/feedentry/entry-123"
                ),
                "title": "Systemforvalter",
                "content_text": (
                    "Vi søker en systemforvalter "
                    "til vårt team."
                ),
                "date_modified": "2026-12-09T08:00:00Z",
                "_feed_entry": {
                    "uuid": "job-123",
                    "status": "ACTIVE",
                    "title": "Systemforvalter",
                    "businessName": "Example AS",
                    "municipal": "Drammen",
                    "sistEndret": "2026-12-09T08:00:00Z",
                },
            }
        ],
    }

    provider = ArbeidsplassenJobProvider()

    candidates = provider.normalize_feed(
        feed_payload
    )

    assert candidates == [
        {
            "source": "arbeidsplassen",
            "source_id": "job-123",
            "title": "Systemforvalter",
            "url": (
                "https://example.test/"
                "api/v1/feedentry/entry-123"
            ),
            "content": (
                "Vi søker en systemforvalter "
                "til vårt team."
            ),
        }
    ]


def test_arbeidsplassen_provider_fetches_feed():
    import io
    import json

    from src.arbeidsplassen_feed import (
        ArbeidsplassenJobProvider,
    )

    payload = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": "Arbeidsplassen",
        "home_page_url": "https://arbeidsplassen.nav.no",
        "feed_url": "https://example.test/api/v1/feed",
        "description": "Stillinger",
        "id": "feed-id",
        "items": [
            {
                "id": "entry-123",
                "url": (
                    "https://example.test/"
                    "api/v1/feedentry/entry-123"
                ),
                "title": "Systemforvalter",
                "content_text": "Stillingsannonse",
                "_feed_entry": {
                    "uuid": "job-123",
                    "status": "ACTIVE",
                    "title": "Systemforvalter",
                    "businessName": "Example AS",
                    "municipal": "Drammen",
                    "sistEndret": "2026-12-09T08:00:00Z",
                },
            }
        ],
    }

    observed = {}

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def fake_opener(
        request,
        timeout=None,
    ):
        observed["url"] = request.full_url
        observed["timeout"] = timeout

        return FakeResponse(
            json.dumps(payload).encode("utf-8")
        )

    provider = ArbeidsplassenJobProvider(
        base_url="https://example.test",
        opener=fake_opener,
        timeout=9.0,
    )

    candidates = provider.fetch_feed()

    assert observed == {
        "url": "https://example.test/api/v1/feed?last=true",
        "timeout": 9.0,
    }

    assert candidates == [
        {
            "source": "arbeidsplassen",
            "source_id": "job-123",
            "title": "Systemforvalter",
            "url": (
                "https://example.test/"
                "api/v1/feedentry/entry-123"
            ),
            "content": "Stillingsannonse",
        }
    ]


def test_arbeidsplassen_provider_filters_inactive_feed_lines():
    from src.arbeidsplassen_feed import (
        ArbeidsplassenJobProvider,
    )

    feed_payload = {
        "items": [
            {
                "id": "entry-active",
                "url": (
                    "https://example.test/"
                    "api/v1/feedentry/entry-active"
                ),
                "title": "Systemforvalter",
                "content_text": "Aktiv stillingsannonse",
                "_feed_entry": {
                    "uuid": "job-active",
                    "status": "ACTIVE",
                    "title": "Systemforvalter",
                    "businessName": "Example AS",
                    "municipal": "Drammen",
                    "sistEndret": "2026-12-09T08:00:00Z",
                },
            },
            {
                "id": "entry-inactive",
                "url": (
                    "https://example.test/"
                    "api/v1/feedentry/entry-inactive"
                ),
                "title": "Utgått systemforvalter",
                "content_text": "Inaktiv stillingsannonse",
                "_feed_entry": {
                    "uuid": "job-inactive",
                    "status": "INACTIVE",
                    "title": "Utgått systemforvalter",
                    "businessName": "Example AS",
                    "municipal": "Drammen",
                    "sistEndret": "2026-12-09T08:00:00Z",
                },
            },
        ],
    }

    provider = ArbeidsplassenJobProvider()

    candidates = provider.normalize_feed(
        feed_payload
    )

    assert candidates == [
        {
            "source": "arbeidsplassen",
            "source_id": "job-active",
            "title": "Systemforvalter",
            "url": (
                "https://example.test/"
                "api/v1/feedentry/entry-active"
            ),
            "content": "Aktiv stillingsannonse",
        }
    ]


def test_arbeidsplassen_provider_sends_bearer_token():
    import io
    import json

    from src.arbeidsplassen_feed import (
        ArbeidsplassenJobProvider,
    )

    observed = {}

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def fake_opener(
        request,
        timeout=None,
    ):
        observed["authorization"] = request.get_header(
            "Authorization"
        )
        observed["accept"] = request.get_header(
            "Accept"
        )

        return FakeResponse(
            json.dumps(
                {
                    "items": [],
                }
            ).encode("utf-8")
        )

    provider = ArbeidsplassenJobProvider(
        base_url="https://example.test",
        token="test-token",
        opener=fake_opener,
    )

    provider.fetch_feed()

    assert observed == {
        "authorization": "Bearer test-token",
        "accept": "application/json",
    }


def test_arbeidsplassen_provider_reads_token_from_environment(
    monkeypatch,
):
    from src.arbeidsplassen_feed import (
        ArbeidsplassenJobProvider,
    )

    monkeypatch.setenv(
        "ARBEIDSPLASSEN_FEED_TOKEN",
        "environment-token",
    )

    provider = ArbeidsplassenJobProvider()

    assert provider.token == "environment-token"


def test_arbeidsplassen_provider_fetches_feed_entry_content():
    import io
    import json

    from src.arbeidsplassen_feed import (
        ArbeidsplassenJobProvider,
    )

    entry_url = (
        "https://example.test/"
        "api/v1/feedentry/entry-123"
    )

    payload = {
        "uuid": "job-123",
        "sistEndret": "2026-12-09T08:00:00Z",
        "status": "ACTIVE",
        "ad_content": {
            "uuid": "job-123",
            "published": "2026-12-01T08:00:00Z",
            "expires": "2026-12-15T23:59:59Z",
            "updated": "2026-12-09T08:00:00Z",
            "title": "Systemforvalter",
            "description": "Vi søker en systemforvalter.",
            "sourceurl": (
                "https://arbeidsplassen.nav.no/"
                "stillinger/stilling/job-123"
            ),
            "applicationUrl": None,
            "applicationDue": "2026-12-15",
            "link": (
                "https://arbeidsplassen.nav.no/"
                "stillinger/stilling/job-123"
            ),
            "workLocations": [
                {
                    "country": "NORGE",
                    "city": "Drammen",
                    "municipal": "Drammen",
                }
            ],
            "contactList": [],
            "occupationCategories": [],
            "categoryList": [],
            "employer": {
                "name": "Example AS",
            },
        },
    }

    observed = {}

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def fake_opener(request, timeout=None):
        observed["url"] = request.full_url
        observed["authorization"] = request.get_header(
            "Authorization"
        )

        return FakeResponse(
            json.dumps(payload).encode("utf-8")
        )

    provider = ArbeidsplassenJobProvider(
        token="test-token",
        opener=fake_opener,
    )

    ad_content = provider.fetch_feed_entry(
        entry_url
    )

    assert observed["url"] == entry_url
    assert observed["authorization"] == (
        "Bearer test-token"
    )

    assert ad_content == payload["ad_content"]


def test_arbeidsplassen_provider_normalizes_feed_ad():
    from src.arbeidsplassen_feed import (
        ArbeidsplassenJobProvider,
    )

    feed_ad = {
        "uuid": "job-123",
        "published": "2026-12-01T08:00:00Z",
        "expires": "2026-12-15T23:59:59Z",
        "updated": "2026-12-09T08:00:00Z",
        "title": "Systemforvalter",
        "description": "Vi søker en systemforvalter.",
        "sourceurl": (
            "https://arbeidsplassen.nav.no/"
            "stillinger/stilling/job-123"
        ),
        "applicationUrl": (
            "https://example.no/apply/job-123"
        ),
        "applicationDue": "2026-12-15",
        "link": (
            "https://arbeidsplassen.nav.no/"
            "stillinger/stilling/job-123"
        ),
        "workLocations": [
            {
                "country": "NORGE",
                "city": "Drammen",
                "municipal": "Drammen",
            }
        ],
        "contactList": [],
        "occupationCategories": [],
        "categoryList": [],
        "employer": {
            "name": "Example AS",
        },
    }

    provider = ArbeidsplassenJobProvider()

    job_ad = provider.normalize_feed_ad(
        feed_ad
    )

    assert job_ad == {
        "position": "Systemforvalter",
        "company": "Example AS",
        "location": "Drammen",
        "deadline": "2026-12-15",
        "url": (
            "https://arbeidsplassen.nav.no/"
            "stillinger/stilling/job-123"
        ),
        "description": "Vi søker en systemforvalter.",
    }


def test_arbeidsplassen_provider_fetches_job_ad():
    import io
    import json

    from src.arbeidsplassen_feed import (
        ArbeidsplassenJobProvider,
    )

    entry_url = (
        "https://example.test/"
        "api/v1/feedentry/entry-123"
    )

    feed_line = {
        "id": "entry-123",
        "url": entry_url,
        "title": "Systemforvalter",
        "content_text": "Stillingsannonse",
        "_feed_entry": {
            "uuid": "job-123",
            "status": "ACTIVE",
            "title": "Systemforvalter",
            "businessName": "Example AS",
            "municipal": "Drammen",
            "sistEndret": "2026-12-09T08:00:00Z",
        },
    }

    entry_payload = {
        "uuid": "job-123",
        "sistEndret": "2026-12-09T08:00:00Z",
        "status": "ACTIVE",
        "ad_content": {
            "uuid": "job-123",
            "published": "2026-12-01T08:00:00Z",
            "expires": "2026-12-15T23:59:59Z",
            "updated": "2026-12-09T08:00:00Z",
            "title": "Systemforvalter",
            "description": "Vi søker en systemforvalter.",
            "sourceurl": (
                "https://arbeidsplassen.nav.no/"
                "stillinger/stilling/job-123"
            ),
            "applicationUrl": (
                "https://example.no/apply/job-123"
            ),
            "applicationDue": "2026-12-15",
            "link": (
                "https://arbeidsplassen.nav.no/"
                "stillinger/stilling/job-123"
            ),
            "workLocations": [
                {
                    "country": "NORGE",
                    "city": "Drammen",
                    "municipal": "Drammen",
                }
            ],
            "contactList": [],
            "occupationCategories": [],
            "categoryList": [],
            "employer": {
                "name": "Example AS",
            },
        },
    }

    observed = {}

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def fake_opener(
        request,
        timeout=None,
    ):
        observed["url"] = request.full_url

        return FakeResponse(
            json.dumps(entry_payload).encode("utf-8")
        )

    provider = ArbeidsplassenJobProvider(
        token="test-token",
        opener=fake_opener,
    )

    job_ad = provider.fetch_job_ad(
        feed_line
    )

    assert observed["url"] == entry_url

    assert job_ad == {
        "position": "Systemforvalter",
        "company": "Example AS",
        "location": "Drammen",
        "deadline": "2026-12-15",
        "url": (
            "https://arbeidsplassen.nav.no/"
            "stillinger/stilling/job-123"
        ),
        "description": "Vi søker en systemforvalter.",
    }


def test_arbeidsplassen_provider_filters_feed_by_profile_relevance():
    from src.arbeidsplassen_feed import (
        ArbeidsplassenJobProvider,
    )

    feed_payload = {
        "items": [
            {
                "id": "entry-relevant",
                "url": (
                    "https://example.test/"
                    "api/v1/feedentry/entry-relevant"
                ),
                "title": "Systemforvalter",
                "content_text": "Relevant stillingsannonse",
                "_feed_entry": {
                    "uuid": "job-relevant",
                    "status": "ACTIVE",
                    "title": "Systemforvalter",
                    "businessName": "Example AS",
                    "municipal": "Drammen",
                    "sistEndret": "2026-12-09T08:00:00Z",
                },
            },
            {
                "id": "entry-irrelevant",
                "url": (
                    "https://example.test/"
                    "api/v1/feedentry/entry-irrelevant"
                ),
                "title": "Butikkmedarbeider",
                "content_text": "Ikke relevant stillingsannonse",
                "_feed_entry": {
                    "uuid": "job-irrelevant",
                    "status": "ACTIVE",
                    "title": "Butikkmedarbeider",
                    "businessName": "Example AS",
                    "municipal": "Bergen",
                    "sistEndret": "2026-12-09T08:00:00Z",
                },
            },
        ],
    }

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
    }

    provider = ArbeidsplassenJobProvider()

    candidates = provider.normalize_feed(
        feed_payload,
        profile=profile,
    )

    assert candidates == [
        {
            "source": "arbeidsplassen",
            "source_id": "job-relevant",
            "title": "Systemforvalter",
            "url": (
                "https://example.test/"
                "api/v1/feedentry/entry-relevant"
            ),
            "content": "Relevant stillingsannonse",
        }
    ]


def test_normalize_feed_accepts_product_data_specialist_with_configured_profile():
    from src.arbeidsplassen_feed import ArbeidsplassenJobProvider
    from src.job_agent import (
        DEFAULT_JOB_SEARCH_CONFIG_PATH,
        load_job_search_profile,
    )

    profile = load_job_search_profile(DEFAULT_JOB_SEARCH_CONFIG_PATH)
    provider = ArbeidsplassenJobProvider()

    feed_payload = {
        "items": [
            {
                "title": "Product Data Specialist",
                "url": "https://example.test/atea-product-data",
                "content_text": (
                    "Product data, master data, "
                    "data quality and automation"
                ),
                "_feed_entry": {
                    "status": "ACTIVE",
                    "title": "Product Data Specialist",
                    "municipal": "Drammen",
                    "uuid": "atea-product-data",
                },
            }
        ]
    }

    diagnostics = {}

    candidates = provider.normalize_feed(
        feed_payload,
        profile=profile,
        diagnostics=diagnostics,
    )

    assert [candidate["title"] for candidate in candidates] == [
        "Product Data Specialist"
    ]


def test_normalize_feed_collects_profile_filter_diagnostics():
    from src.arbeidsplassen_feed import ArbeidsplassenJobProvider

    provider = ArbeidsplassenJobProvider()

    feed_payload = {
        "items": [
            {
                "_feed_entry": {
                    "status": "ACTIVE",
                    "title": "Systemforvalter",
                    "municipal": "Drammen",
                    "uuid": "accepted",
                },
                "title": "Systemforvalter",
                "url": "accepted-url",
                "content_text": "Relevant stilling",
            },
            {
                "_feed_entry": {
                    "status": "ACTIVE",
                    "title": "Sykepleier",
                    "municipal": "Drammen",
                    "uuid": "role-rejected",
                },
                "title": "Sykepleier",
                "url": "role-rejected-url",
                "content_text": "Feil rolle",
            },
            {
                "_feed_entry": {
                    "status": "ACTIVE",
                    "title": "Systemforvalter",
                    "municipal": "Fredrikstad, Østfold",
                    "uuid": "location-rejected",
                },
                "title": "Systemforvalter",
                "url": "location-rejected-url",
                "content_text": "Feil sted",
            },
            {
                "_feed_entry": {
                    "status": "INACTIVE",
                    "title": "Systemforvalter",
                    "municipal": "Drammen",
                    "uuid": "inactive",
                },
                "title": "Systemforvalter",
                "url": "inactive-url",
                "content_text": "Inaktiv stilling",
            },
        ]
    }

    profile = {
        "preferred_roles": [
            "systemforvalter",
        ],
        "preferred_locations": [
            "Drammen",
        ],
    }

    diagnostics = {}

    result = provider.normalize_feed(
        feed_payload,
        profile=profile,
        diagnostics=diagnostics,
    )

    assert result == [
        {
            "source": "arbeidsplassen",
            "title": "Systemforvalter",
            "url": "accepted-url",
            "content": "Relevant stilling",
            "source_id": "accepted",
        }
    ]

    assert diagnostics == {
        "items": 4,
        "active": 3,
        "inactive": 1,
        "role_rejected": 1,
        "role_rejected_titles": ["Sykepleier"],
        "location_rejected": 1,
        "returned": 1,
    }


def test_normalize_feed_diagnostics_include_role_rejected_titles():
    from src.arbeidsplassen_feed import ArbeidsplassenJobProvider

    provider = ArbeidsplassenJobProvider()

    feed_payload = {
        "items": [
            {
                "_feed_entry": {
                    "status": "ACTIVE",
                    "title": "Systemforvalter",
                    "municipal": "Drammen",
                    "uuid": "accepted",
                },
                "title": "Systemforvalter",
                "url": "accepted-url",
                "content_text": "Relevant stilling",
            },
            {
                "_feed_entry": {
                    "status": "ACTIVE",
                    "title": "Teknisk rådgiver",
                    "municipal": "Drammen",
                    "uuid": "role-rejected",
                },
                "title": "Teknisk rådgiver",
                "url": "role-rejected-url",
                "content_text": "Avvist av rollefilter",
            },
        ]
    }

    profile = {
        "preferred_roles": [
            "systemforvalter",
        ],
        "preferred_locations": [
            "Drammen",
        ],
    }

    diagnostics = {}

    result = provider.normalize_feed(
        feed_payload,
        profile=profile,
        diagnostics=diagnostics,
    )

    assert result == [
        {
            "source": "arbeidsplassen",
            "title": "Systemforvalter",
            "url": "accepted-url",
            "content": "Relevant stilling",
            "source_id": "accepted",
        }
    ]

    assert diagnostics["role_rejected"] == 1
    assert diagnostics["role_rejected_titles"] == [
        "Teknisk rådgiver",
    ]


def test_normalize_feed_diagnostics_count_first_rejection_and_reset():
    from src.arbeidsplassen_feed import ArbeidsplassenJobProvider

    provider = ArbeidsplassenJobProvider()
    diagnostics = {}
    payload = {
        "items": [
            {
                "_feed_entry": {
                    "status": "ACTIVE",
                    "title": "Sykepleier",
                    "municipal": "Bergen",
                }
            }
        ]
    }

    assert provider.normalize_feed(
        payload,
        profile={
            "preferred_roles": ["systemforvalter"],
            "preferred_locations": ["Drammen"],
        },
        diagnostics=diagnostics,
    ) == []
    assert diagnostics["role_rejected"] == 1
    assert diagnostics["location_rejected"] == 0

    assert provider.normalize_feed({}, diagnostics=diagnostics) == []
    assert diagnostics == {
        "items": 0,
        "active": 0,
        "inactive": 0,
        "role_rejected": 0,
        "role_rejected_titles": [],
        "location_rejected": 0,
        "returned": 0,
    }


def test_arbeidsplassen_provider_fetch_feed_accepts_profile():
    import io
    import json

    from src.arbeidsplassen_feed import (
        ArbeidsplassenJobProvider,
    )

    payload = {
        "items": [
            {
                "title": "Systemforvalter",
                "url": "https://example.test/systemforvalter",
                "content_text": "Relevant stillingsannonse",
                "_feed_entry": {
                    "status": "ACTIVE",
                    "title": "Systemforvalter",
                    "municipal": "Drammen",
                },
            },
        ],
    }

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def fake_opener(
        request,
        timeout=None,
    ):
        return FakeResponse(
            json.dumps(payload).encode("utf-8")
        )

    profile = {
        "preferred_roles": ["systemforvalter"],
        "preferred_locations": ["Drammen"],
    }

    provider = ArbeidsplassenJobProvider(
        base_url="https://example.test",
        opener=fake_opener,
    )

    candidates = provider.fetch_feed(
        profile=profile,
    )

    assert candidates == [
        {
            "source": "arbeidsplassen",
            "title": "Systemforvalter",
            "url": "https://example.test/systemforvalter",
            "content": "Relevant stillingsannonse",
        }
    ]


def test_fetch_feed_collects_diagnostics_across_pages():
    import io
    import json

    from src.arbeidsplassen_feed import ArbeidsplassenJobProvider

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

    pages = {
        "https://example.test/api/v1/feed?last=true": {
            "items": [
                item("accepted-1", "ACTIVE", "Systemforvalter", "Drammen"),
                item("inactive", "INACTIVE", "Systemforvalter", "Drammen"),
                item("role-rejected", "ACTIVE", "Sykepleier", "Drammen"),
            ],
            "next_url": "/page-2",
        },
        "https://example.test/page-2": {
            "items": [
                item("accepted-2", "ACTIVE", "Systemforvalter", "Drammen"),
                item("location-rejected", "ACTIVE", "Systemforvalter", "Fredrikstad, Østfold"),
                item("role-rejected-2", "ACTIVE", "Teknisk rådgiver", "Drammen"),
            ],
        },
    }
    observed_urls = []

    def fake_opener(request, timeout=None):
        observed_urls.append(request.full_url)
        return io.BytesIO(
            json.dumps(pages[request.full_url]).encode("utf-8")
        )

    provider = ArbeidsplassenJobProvider(
        base_url="https://example.test",
        opener=fake_opener,
    )
    diagnostics = {}

    candidates = provider.fetch_feed(
        profile={
            "preferred_roles": ["systemforvalter"],
            "preferred_locations": ["Drammen"],
        },
        diagnostics=diagnostics,
    )

    assert observed_urls == list(pages)
    assert [candidate["source_id"] for candidate in candidates] == [
        "accepted-1",
        "accepted-2",
    ]
    assert provider.inactive_uuids == ["inactive"]
    assert diagnostics == {
        "items": 6,
        "active": 5,
        "inactive": 1,
        "role_rejected": 2,
        "role_rejected_titles": ["Sykepleier", "Teknisk rådgiver"],
        "location_rejected": 1,
        "returned": 2,
    }


def test_fetch_feed_resets_diagnostics_when_not_modified():
    import io

    from src.arbeidsplassen_feed import ArbeidsplassenJobProvider

    def fake_opener(request, timeout=None):
        response = io.BytesIO()
        response.status = 304
        return response

    provider = ArbeidsplassenJobProvider(opener=fake_opener)
    diagnostics = {"items": 99, "inactive": 99}

    assert provider.fetch_feed(diagnostics=diagnostics) == []
    assert diagnostics == {
        "items": 0,
        "active": 0,
        "inactive": 0,
        "role_rejected": 0,
        "role_rejected_titles": [],
        "location_rejected": 0,
        "returned": 0,
    }


def test_arbeidsplassen_provider_maps_active_last_page_to_candidate_with_source_id():
    import io
    import json

    from src.arbeidsplassen_feed import (
        ArbeidsplassenJobProvider,
    )

    payload = {
        "next_url": None,
        "items": [
            {
                "id": "entry-active",
                "url": (
                    "https://example.test/"
                    "api/v1/feedentry/entry-active"
                ),
                "title": "Systemforvalter",
                "content_text": "Aktiv relevant annonse",
                "_feed_entry": {
                    "uuid": "job-active",
                    "status": "ACTIVE",
                    "title": "Systemforvalter",
                    "businessName": "Relevant AS",
                    "municipal": "Drammen",
                    "sistEndret": "2026-12-09T09:00:00Z",
                },
            }
        ],
    }

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def fake_opener(
        request,
        timeout=None,
    ):
        return FakeResponse(
            json.dumps(payload).encode("utf-8")
        )

    provider = ArbeidsplassenJobProvider(
        base_url="https://example.test",
        opener=fake_opener,
    )

    candidates = provider.fetch_feed(
        profile={
            "preferred_roles": [
                "systemforvalter",
            ],
            "preferred_locations": [
                "Drammen",
            ],
        }
    )

    assert candidates == [
        {
            "source": "arbeidsplassen",
            "source_id": "job-active",
            "title": "Systemforvalter",
            "url": (
                "https://example.test/"
                "api/v1/feedentry/entry-active"
            ),
            "content": "Aktiv relevant annonse",
        }
    ]


def test_arbeidsplassen_provider_follows_next_url_when_first_page_has_no_candidates():
    import io
    import json

    from src.arbeidsplassen_feed import (
        ArbeidsplassenJobProvider,
    )

    first_url = (
        "https://example.test/api/v1/feed?last=true"
    )
    next_url = (
        "https://example.test/api/v1/feed/page-2"
    )

    first_payload = {
        "next_url": next_url,
        "items": [
            {
                "id": "entry-inactive",
                "url": (
                    "https://example.test/"
                    "api/v1/feedentry/entry-inactive"
                ),
                "title": "Systemforvalter",
                "content_text": "Inaktiv annonse",
                "_feed_entry": {
                    "uuid": "job-inactive",
                    "status": "INACTIVE",
                    "title": "Systemforvalter",
                    "businessName": "Example AS",
                    "municipal": "Drammen",
                    "sistEndret": "2026-12-09T08:00:00Z",
                },
            }
        ],
    }

    second_payload = {
        "next_url": None,
        "items": [
            {
                "id": "entry-active",
                "url": (
                    "https://example.test/"
                    "api/v1/feedentry/entry-active"
                ),
                "title": "Systemforvalter",
                "content_text": "Aktiv relevant annonse",
                "_feed_entry": {
                    "uuid": "job-active",
                    "status": "ACTIVE",
                    "title": "Systemforvalter",
                    "businessName": "Relevant AS",
                    "municipal": "Drammen",
                    "sistEndret": "2026-12-09T09:00:00Z",
                },
            }
        ],
    }

    observed_urls = []

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def fake_opener(
        request,
        timeout=None,
    ):
        observed_urls.append(request.full_url)

        payload = (
            first_payload
            if request.full_url == first_url
            else second_payload
        )

        return FakeResponse(
            json.dumps(payload).encode("utf-8")
        )

    provider = ArbeidsplassenJobProvider(
        base_url="https://example.test",
        token="test-token",
        opener=fake_opener,
    )

    candidates = provider.fetch_feed(
        profile={
            "preferred_roles": [
                "systemforvalter",
            ],
            "preferred_locations": [
                "Drammen",
            ],
        }
    )

    assert observed_urls == [
        first_url,
        next_url,
    ]

    assert candidates == [
        {
            "source": "arbeidsplassen",
            "source_id": "job-active",
            "title": "Systemforvalter",
            "url": (
                "https://example.test/"
                "api/v1/feedentry/entry-active"
            ),
            "content": "Aktiv relevant annonse",
        }
    ]


def test_arbeidsplassen_provider_starts_from_supplied_cursor():
    import io
    import json

    from src.arbeidsplassen_feed import (
        ArbeidsplassenJobProvider,
    )

    observed_urls = []

    payload = {
        "id": "feed-current-456",
        "next_url": None,
        "next_id": None,
        "items": [
            {
                "id": "entry-active",
                "url": (
                    "/api/v1/feedentry/entry-active"
                ),
                "title": "Systemforvalter",
                "content_text": "Aktiv annonse",
                "_feed_entry": {
                    "uuid": "job-active",
                    "status": "ACTIVE",
                    "title": "Systemforvalter",
                    "businessName": "Example AS",
                    "municipal": "Drammen",
                    "sistEndret": "2026-12-09T10:00:00Z",
                },
            }
        ],
    }

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def fake_opener(
        request,
        timeout=None,
    ):
        observed_urls.append(request.full_url)

        return FakeResponse(
            json.dumps(payload).encode("utf-8")
        )

    provider = ArbeidsplassenJobProvider(
        base_url="https://example.test",
        cursor="/api/v1/feed/feed-saved-123",
        opener=fake_opener,
    )

    candidates = provider.fetch_feed(
        profile={
            "preferred_roles": [
                "systemforvalter",
            ],
            "preferred_locations": [
                "Drammen",
            ],
        }
    )

    assert observed_urls == [
        (
            "https://example.test/"
            "api/v1/feed/feed-saved-123"
        ),
    ]

    assert candidates == [
        {
            "source": "arbeidsplassen",
            "source_id": "job-active",
            "title": "Systemforvalter",
            "url": (
                "https://example.test/"
                "api/v1/feedentry/entry-active"
            ),
            "content": "Aktiv annonse",
        }
    ]


def test_arbeidsplassen_provider_bootstraps_from_last_feed_position():
    import io
    import json

    from src.arbeidsplassen_feed import (
        ArbeidsplassenJobProvider,
    )

    observed_urls = []

    payload = {
        "id": "feed-last-123",
        "next_url": None,
        "next_id": None,
        "items": [
            {
                "id": "entry-active",
                "url": (
                    "/api/v1/feedentry/entry-active"
                ),
                "title": "Systemforvalter",
                "content_text": "Aktiv annonse",
                "_feed_entry": {
                    "uuid": "job-active",
                    "status": "ACTIVE",
                    "title": "Systemforvalter",
                    "businessName": "Example AS",
                    "municipal": "Drammen",
                    "sistEndret": "2026-12-09T09:00:00Z",
                },
            }
        ],
    }

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def fake_opener(
        request,
        timeout=None,
    ):
        observed_urls.append(request.full_url)

        return FakeResponse(
            json.dumps(payload).encode("utf-8")
        )

    provider = ArbeidsplassenJobProvider(
        base_url="https://example.test",
        opener=fake_opener,
    )

    candidates = provider.fetch_feed(
        profile={
            "preferred_roles": [
                "systemforvalter",
            ],
            "preferred_locations": [
                "Drammen",
            ],
        }
    )

    assert observed_urls == [
        "https://example.test/api/v1/feed?last=true",
    ]

    assert candidates == [
        {
            "source": "arbeidsplassen",
            "source_id": "job-active",
            "title": "Systemforvalter",
            "url": (
                "https://example.test/"
                "api/v1/feedentry/entry-active"
            ),
            "content": "Aktiv annonse",
        }
    ]


def test_arbeidsplassen_provider_fetch_feed_walks_next_pages():
    import io
    import json

    from src.arbeidsplassen_feed import (
        ArbeidsplassenJobProvider,
    )

    pages = [
        {
            "items": [],
            "next_url": "/api/v1/feed/page2",
            "next_id": "page2",
        },
        {
            "items": [
                {
                    "title": "Systemforvalter",
                    "url": "/api/v1/feedentry/entry-123",
                    "content_text": "Relevant stillingsannonse",
                    "_feed_entry": {
                        "status": "ACTIVE",
                        "title": "Systemforvalter",
                        "municipal": "Drammen",
                    },
                },
            ],
            "next_url": None,
            "next_id": None,
        },
    ]

    observed_urls = []

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def fake_opener(
        request,
        timeout=None,
    ):
        observed_urls.append(request.full_url)
        return FakeResponse(
            json.dumps(
                pages[len(observed_urls) - 1]
            ).encode("utf-8")
        )

    provider = ArbeidsplassenJobProvider(
        base_url="https://example.test",
        opener=fake_opener,
    )

    candidates = provider.fetch_feed()

    assert observed_urls == [
        "https://example.test/api/v1/feed?last=true",
        "https://example.test/api/v1/feed/page2",
    ]
    assert candidates[0]["url"] == (
        "https://example.test/api/v1/feedentry/entry-123"
    )


def test_arbeidsplassen_provider_fetch_feed_entry_accepts_json_wrapper():
    import io
    import json

    from src.arbeidsplassen_feed import (
        ArbeidsplassenJobProvider,
    )

    payload = {
        "uuid": "job-123",
        "json": {
            "title": "Systemforvalter",
            "description": "Vi søker en systemforvalter.",
            "employer": {"name": "Example AS"},
            "workLocations": [
                {"municipal": "Drammen"},
            ],
            "applicationDue": "2026-12-15",
            "sourceurl": (
                "https://example.test/"
                "stillinger/stilling/job-123"
            ),
        },
    }

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def fake_opener(
        request,
        timeout=None,
    ):
        return FakeResponse(
            json.dumps(payload).encode("utf-8")
        )

    provider = ArbeidsplassenJobProvider(
        base_url="https://example.test",
        opener=fake_opener,
    )

    ad_content = provider.fetch_feed_entry(
        "/api/v1/feedentry/entry-123"
    )

    assert ad_content == payload["json"]


def test_arbeidsplassen_retries_401_with_public_token():
    import io
    import json
    from urllib.error import HTTPError

    from src.arbeidsplassen_feed import ArbeidsplassenJobProvider

    attempts = []

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def fake_opener(request, timeout=None):
        auth = request.get_header("Authorization")
        attempts.append((request.full_url, auth))

        if request.full_url.endswith("/api/publicToken"):
            return FakeResponse(
                b"Current public token for Nav Job Vacancy Feed:\n"
                b"public-test-token"
            )

        if auth == "Bearer old-token":
            raise HTTPError(
                request.full_url, 401,
                "Unauthorized", {}, None
            )

        if auth == "Bearer public-test-token":
            return FakeResponse(json.dumps({
                "items": [],
                "next_url": None,
                "next_id": None,
            }).encode("utf-8"))

        raise AssertionError("Unexpected request")

    provider = ArbeidsplassenJobProvider(
        base_url="https://example.test",
        token="old-token",
        opener=fake_opener,
        max_pages_per_poll=1,
    )

    result = provider.fetch_feed()

    assert result == []
    assert attempts == [
        (
            "https://example.test/api/v1/feed?last=true",
            "Bearer old-token",
        ),
        (
            "https://example.test/api/publicToken",
            None,
        ),
        (
            "https://example.test/api/v1/feed?last=true",
            "Bearer public-test-token",
        ),
    ]
