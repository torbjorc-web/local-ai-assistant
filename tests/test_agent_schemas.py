import pytest
from pydantic import ValidationError

from src.schemas import (
    AgentChatRequest,
    AgentChatResponse,
    AgentToolExecutionResponse,
)


def test_agent_chat_request_validates_message_length():
    assert AgentChatRequest(message="Question").message == "Question"

    with pytest.raises(ValidationError):
        AgentChatRequest(message="")

    with pytest.raises(ValidationError):
        AgentChatRequest(message="x" * 10_001)


def test_agent_chat_response_exposes_tool_names_and_arguments():
    response = AgentChatResponse(
        content="The title is Example Domain.",
        rounds=2,
        tools=[
            AgentToolExecutionResponse(
                name="ego_read_page",
                arguments={"url": "https://example.com"},
            ),
        ],
    )

    assert response.model_dump() == {
        "content": "The title is Example Domain.",
        "rounds": 2,
        "tools": [
            {
                "name": "ego_read_page",
                "arguments": {"url": "https://example.com"},
            }
        ],
    }
