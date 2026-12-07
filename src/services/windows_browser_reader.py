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

    async def close(self):
        try:
            await self._browser.close()
        finally:
            if self._playwright is not None:
                await self._playwright.stop()

    async def read(
        self,
        *,
        url: str,
        full_page: bool = False,
        task_name: str = "Local AI read-only task",
    ) -> dict:
        context = await self._browser.new_context()

        try:
            page = await context.new_page()

            await page.goto(url)

            task_space_id = self._next_task_space_id
            self._next_task_space_id += 1

            return {
                "task_space_id": task_space_id,
                "page": f"page-{task_space_id}",
                "title": await page.title(),
                "url": page.url,
                "snapshot": await page.content(),
            }
        finally:
            await context.close()


async def create_windows_browser_reader(
    *,
    playwright_factory=None,
):
    if playwright_factory is None:
        from playwright.async_api import async_playwright

        playwright_factory = async_playwright

    playwright = await playwright_factory().start()

    browser = await playwright.chromium.launch(
        headless=True,
    )

    return WindowsBrowserReader(
        browser=browser,
        playwright=playwright,
    )
