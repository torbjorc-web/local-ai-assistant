class WindowsBrowserReader:
    def __init__(
        self,
        *,
        browser,
        playwright=None,
    ):
        self._browser = browser
        self._playwright = playwright
        self._next_task_space_id = 1

    def close(self):
        self._browser.close()

        if self._playwright is not None:
            self._playwright.stop()

    def read(
        self,
        *,
        url: str,
        full_page: bool = False,
        task_name: str = "Local AI read-only task",
    ) -> dict:
        context = self._browser.new_context()

        try:
            page = context.new_page()

            page.goto(url)

            task_space_id = self._next_task_space_id
            self._next_task_space_id += 1

            return {
                "task_space_id": task_space_id,
                "page": f"page-{task_space_id}",
                "title": page.title(),
                "url": page.url,
                "snapshot": page.content(),
            }
        finally:
            context.close()


def create_windows_browser_reader(
    *,
    playwright_factory=None,
):
    if playwright_factory is None:
        from playwright.sync_api import sync_playwright

        playwright_factory = sync_playwright

    playwright = playwright_factory().start()

    browser = playwright.chromium.launch(
        headless=True,
    )

    return WindowsBrowserReader(
        browser=browser,
        playwright=playwright,
    )
