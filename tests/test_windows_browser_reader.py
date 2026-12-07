def test_windows_browser_reader_returns_read_result():
    from src.services.windows_browser_reader import (
        WindowsBrowserReader,
    )

    class FakePage:
        url = "https://example.com/jobs/123"

        def goto(self, url):
            self.url = url

        def title(self):
            return "Systemforvalter"

        def content(self):
            return "<html><body>Job advertisement</body></html>"

    class FakeContext:
        def new_page(self):
            return FakePage()

        def close(self):
            pass

    class FakeBrowser:
        def new_context(self):
            return FakeContext()

    reader = WindowsBrowserReader(
        browser=FakeBrowser(),
    )

    result = reader.read(
        url="https://example.com/jobs/123",
        full_page=False,
        task_name="Daily JobAgent read",
    )

    assert result == {
        "task_space_id": 1,
        "page": "page-1",
        "title": "Systemforvalter",
        "url": "https://example.com/jobs/123",
        "snapshot": (
            "<html><body>Job advertisement</body></html>"
        ),
    }


def test_windows_browser_reader_closes_isolated_context_after_read():
    from src.services.windows_browser_reader import (
        WindowsBrowserReader,
    )

    observed = {
        "contexts_created": 0,
        "contexts_closed": 0,
    }

    class FakePage:
        url = "https://example.com/jobs/123"

        def goto(self, url):
            self.url = url

        def title(self):
            return "Systemforvalter"

        def content(self):
            return "<html>Job advertisement</html>"

    class FakeContext:
        def new_page(self):
            return FakePage()

        def close(self):
            observed["contexts_closed"] += 1

    class FakeBrowser:
        def new_context(self):
            observed["contexts_created"] += 1
            return FakeContext()

    reader = WindowsBrowserReader(
        browser=FakeBrowser(),
    )

    reader.read(
        url="https://example.com/jobs/123",
        full_page=False,
        task_name="Daily JobAgent read",
    )

    assert observed["contexts_created"] == 1
    assert observed["contexts_closed"] == 1


def test_windows_browser_reader_closes_context_when_navigation_fails():
    import pytest

    from src.services.windows_browser_reader import (
        WindowsBrowserReader,
    )

    observed = {
        "contexts_created": 0,
        "contexts_closed": 0,
    }

    class FakePage:
        def goto(self, url):
            raise RuntimeError("navigation failed")

    class FakeContext:
        def new_page(self):
            return FakePage()

        def close(self):
            observed["contexts_closed"] += 1

    class FakeBrowser:
        def new_context(self):
            observed["contexts_created"] += 1
            return FakeContext()

    reader = WindowsBrowserReader(
        browser=FakeBrowser(),
    )

    with pytest.raises(
        RuntimeError,
        match="navigation failed",
    ):
        reader.read(
            url="https://example.com/jobs/123",
            full_page=False,
            task_name="Daily JobAgent read",
        )

    assert observed["contexts_created"] == 1
    assert observed["contexts_closed"] == 1


def test_create_windows_browser_reader_uses_isolated_headless_browser():
    from src.services.windows_browser_reader import (
        WindowsBrowserReader,
        create_windows_browser_reader,
    )

    observed = {}

    class FakeChromium:
        def launch(self, *, headless):
            observed["headless"] = headless
            return object()

    class FakePlaywright:
        chromium = FakeChromium()

    class FakePlaywrightManager:
        def start(self):
            observed["started"] = True
            return FakePlaywright()

    reader = create_windows_browser_reader(
        playwright_factory=lambda: FakePlaywrightManager(),
    )

    assert isinstance(
        reader,
        WindowsBrowserReader,
    )
    assert observed["started"] is True
    assert observed["headless"] is True


def test_created_windows_browser_reader_closes_browser_and_playwright():
    from src.services.windows_browser_reader import (
        create_windows_browser_reader,
    )

    observed = {
        "browser_closed": 0,
        "playwright_stopped": 0,
    }

    class FakeBrowser:
        def close(self):
            observed["browser_closed"] += 1

    class FakeChromium:
        def launch(self, *, headless):
            return FakeBrowser()

    class FakePlaywright:
        chromium = FakeChromium()

        def stop(self):
            observed["playwright_stopped"] += 1

    class FakePlaywrightManager:
        def start(self):
            return FakePlaywright()

    reader = create_windows_browser_reader(
        playwright_factory=lambda: FakePlaywrightManager(),
    )

    reader.close()

    assert observed["browser_closed"] == 1
    assert observed["playwright_stopped"] == 1
