import asyncio
import json
import logging
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from types import TracebackType
from typing import Awaitable, Callable, Generator, ParamSpec, TypeVar


_logger = logging.getLogger("jobagent.timing")
_candidate_index: ContextVar[int | None] = ContextVar(
    "jobagent_candidate_index", default=None
)
P = ParamSpec("P")
R = TypeVar("R")


@contextmanager
def candidate_context(index: int) -> Generator[None, None, None]:
    token = _candidate_index.set(index)
    try:
        yield
    finally:
        _candidate_index.reset(token)


class measure:
    def __init__(self, phase: str) -> None:
        self.phase = phase

    def __enter__(self) -> None:
        self.started = time.perf_counter()

    def __exit__(
        self,
        error_type: type[BaseException] | None,
        error: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        event: dict[str, str | int | float] = {
            "event": "jobagent_timing",
            "phase": self.phase,
            "duration_ms": round((time.perf_counter() - self.started) * 1000, 3),
            "status": (
                "cancelled" if isinstance(error, asyncio.CancelledError)
                else "failure" if error is not None
                else "success"
            ),
        }
        index = _candidate_index.get()
        if index is not None:
            event["candidate_index"] = index
        if error_type is not None:
            event["exception_type"] = error_type.__name__
        _logger.info("%s", json.dumps(event))


def timed(phase: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    def decorate(func: Callable[P, R]) -> Callable[P, R]:
        @wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            with measure(phase):
                return func(*args, **kwargs)
        return wrapper
    return decorate


def timed_async(
    phase: str,
) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]:
    def decorate(func: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        @wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            with measure(phase):
                return await func(*args, **kwargs)
        return wrapper
    return decorate
