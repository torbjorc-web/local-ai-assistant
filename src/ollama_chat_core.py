from collections.abc import Mapping, Sequence
from typing import Protocol, TypeVar


ResponseT = TypeVar("ResponseT", covariant=True)


class ChatClient(Protocol[ResponseT]):
    def chat(
        self, *, model: str, messages: Sequence[Mapping[str, str]]
    ) -> ResponseT: ...


def call_chat(
    client: ChatClient[ResponseT],
    *,
    model: str,
    messages: Sequence[Mapping[str, str]],
) -> ResponseT:
    return client.chat(model=model, messages=messages)
