import pytest


@pytest.mark.anyio
async def test_windows_browser_reader_returns_read_result():
    from src.services.windows_browser_reader import (
        WindowsBrowserReader,
    )

    class FakePage:
        url = "https://example.com/jobs/123"

        async def goto(self, url):
            self.url = url

        async def title(self):
            return "Systemforvalter"

        async def content(self):
            return "<html><body>Job advertisement</body></html>"

    class FakeContext:
        async def new_page(self):
            return FakePage()

        async def close(self):
            pass

    class FakeBrowser:
        async def new_context(self):
            return FakeContext()

    reader = WindowsBrowserReader(
        browser=FakeBrowser(),
    )

    result = await reader.read(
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


@pytest.mark.anyio
async def test_windows_browser_reader_closes_isolated_context_after_read():
    from src.services.windows_browser_reader import (
        WindowsBrowserReader,
    )

    observed = {
        "contexts_created": 0,
        "contexts_closed": 0,
    }

    class FakePage:
        url = "https://example.com/jobs/123"

        async def goto(self, url):
            self.url = url

        async def title(self):
            return "Systemforvalter"

        async def content(self):
            return "<html>Job advertisement</html>"

    class FakeContext:
        async def new_page(self):
            return FakePage()

        async def close(self):
            observed["contexts_closed"] += 1

    class FakeBrowser:
        async def new_context(self):
            observed["contexts_created"] += 1
            return FakeContext()

    reader = WindowsBrowserReader(
        browser=FakeBrowser(),
    )

    await reader.read(
        url="https://example.com/jobs/123",
        full_page=False,
        task_name="Daily JobAgent read",
    )

    assert observed["contexts_created"] == 1
    assert observed["contexts_closed"] == 1


@pytest.mark.anyio
async def test_windows_browser_reader_closes_context_when_navigation_fails():
    from src.services.windows_browser_reader import (
        WindowsBrowserReader,
    )

    observed = {
        "contexts_created": 0,
        "contexts_closed": 0,
    }

    class FakePage:
        async def goto(self, url):
            raise RuntimeError("navigation failed")

    class FakeContext:
        async def new_page(self):
            return FakePage()

        async def close(self):
            observed["contexts_closed"] += 1

    class FakeBrowser:
        async def new_context(self):
            observed["contexts_created"] += 1
            return FakeContext()

    reader = WindowsBrowserReader(
        browser=FakeBrowser(),
    )

    with pytest.raises(
        RuntimeError,
        match="navigation failed",
    ):
        await reader.read(
            url="https://example.com/jobs/123",
            full_page=False,
            task_name="Daily JobAgent read",
        )

    assert observed["contexts_created"] == 1
    assert observed["contexts_closed"] == 1


@pytest.mark.anyio
async def test_created_windows_browser_reader_closes_browser_and_playwright():
    from src.services.windows_browser_reader import (
        create_windows_browser_reader,
    )

    observed = {
        "browser_closed": 0,
        "playwright_stopped": 0,
    }

    class FakeBrowser:
        async def close(self):
            observed["browser_closed"] += 1

    class FakeChromium:
        async def launch(self, *, headless):
            return FakeBrowser()

    class FakePlaywright:
        chromium = FakeChromium()

        async def stop(self):
            observed["playwright_stopped"] += 1

    class FakePlaywrightManager:
        async def start(self):
            return FakePlaywright()

    reader = await create_windows_browser_reader(
        playwright_factory=lambda: FakePlaywrightManager(),
    )

    await reader.close()

    assert observed["browser_closed"] == 1
    assert observed["playwright_stopped"] == 1


@pytest.mark.anyio
async def test_create_windows_browser_reader_uses_async_playwright():
    from src.services.windows_browser_reader import (
        WindowsBrowserReader,
        create_windows_browser_reader,
    )

    observed = {}

    class FakeBrowser:
        pass

    class FakeChromium:
        async def launch(self, *, headless):
            observed["headless"] = headless
            return FakeBrowser()

    class FakePlaywright:
        chromium = FakeChromium()

        async def stop(self):
            observed["stopped"] = True

    class FakePlaywrightManager:
        async def start(self):
            observed["started"] = True
            return FakePlaywright()

    reader = await create_windows_browser_reader(
        playwright_factory=lambda: FakePlaywrightManager(),
    )

    assert isinstance(
        reader,
        WindowsBrowserReader,
    )
    assert observed["started"] is True
    assert observed["headless"] is True


@pytest.mark.anyio
async def test_windows_browser_reader_reads_with_async_browser():
    from src.services.windows_browser_reader import (
        WindowsBrowserReader,
    )

    observed = {}

    class FakePage:
        url = "https://example.com/jobs/123"

        async def goto(self, url):
            observed["goto"] = url
            self.url = url

        async def title(self):
            return "Systemforvalter"

        async def content(self):
            return "<html><body>Job advertisement</body></html>"

    class FakeContext:
        async def new_page(self):
            return FakePage()

        async def close(self):
            observed["context_closed"] = True

    class FakeBrowser:
        async def new_context(self):
            observed["context_created"] = True
            return FakeContext()

    reader = WindowsBrowserReader(
        browser=FakeBrowser(),
    )

    result = await reader.read(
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

    assert observed["context_created"] is True
    assert observed["context_closed"] is True


@pytest.mark.anyio
async def test_windows_browser_reader_closes_async_context_when_navigation_fails():
    import pytest

    from src.services.windows_browser_reader import (
        WindowsBrowserReader,
    )

    observed = {
        "contexts_created": 0,
        "contexts_closed": 0,
    }

    class FakePage:
        async def goto(self, url):
            raise RuntimeError("navigation failed")

    class FakeContext:
        async def new_page(self):
            return FakePage()

        async def close(self):
            observed["contexts_closed"] += 1

    class FakeBrowser:
        async def new_context(self):
            observed["contexts_created"] += 1
            return FakeContext()

    reader = WindowsBrowserReader(
        browser=FakeBrowser(),
    )

    with pytest.raises(
        RuntimeError,
        match="navigation failed",
    ):
        await reader.read(
            url="https://example.com/jobs/123",
            full_page=False,
            task_name="Daily JobAgent read",
        )

    assert observed["contexts_created"] == 1
    assert observed["contexts_closed"] == 1
