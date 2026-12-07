from contextlib import asynccontextmanager
import os

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from src.services.windows_browser_reader import (
    create_windows_browser_reader,
)


@asynccontextmanager
async def lifespan(app):
    await startup_browser_reader()

    try:
        yield
    finally:
        await shutdown_browser_reader()


app = FastAPI(
    lifespan=lifespan,
)
browser_reader = None


async def startup_browser_reader():
    global browser_reader

    browser_reader = await create_windows_browser_reader()


async def shutdown_browser_reader():
    global browser_reader

    if browser_reader is not None:
        await browser_reader.close()
        browser_reader = None


def ego_browser_is_available() -> bool:
    return True


@app.get("/health")
def health():
    api_key_configured = bool(
        os.getenv("EGO_BRIDGE_API_KEY", "").strip()
    )

    return {
        "status": "ok",
        "ego_browser_found": ego_browser_is_available(),
        "api_key_configured": api_key_configured,
    }


class ReadPageRequest(BaseModel):
    url: str
    full_page: bool = False
    task_name: str = "Local AI read-only task"


@app.post("/v1/read")
async def read_page_endpoint(
    request: ReadPageRequest,
    x_api_key: str | None = Header(
        default=None,
        alias="X-API-Key",
    ),
):
    expected_api_key = os.getenv(
        "EGO_BRIDGE_API_KEY",
        "",
    ).strip()

    if (
        not expected_api_key
        or x_api_key != expected_api_key
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid API key.",
        )

    if not request.url.startswith(
        ("http://", "https://")
    ):
        raise HTTPException(
            status_code=422,
            detail="url must start with http:// or https://",
        )

    if not request.task_name.strip():
        raise HTTPException(
            status_code=422,
            detail="task_name must not be empty",
        )

    if browser_reader is None:
        raise HTTPException(
            status_code=503,
            detail="Browser reader is unavailable.",
        )

    return await browser_reader.read(
        url=request.url,
        full_page=request.full_page,
        task_name=request.task_name.strip(),
    )
