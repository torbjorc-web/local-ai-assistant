from typing import Any, Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str
    application: str


class ChatRequest(BaseModel):
    message: str = Field(
        min_length=1,
        max_length=10_000,
    )

    conversation_id: str | None = None
    web_enabled: bool = False


class AgentChatRequest(BaseModel):
    message: str = Field(
        min_length=1,
        max_length=10_000,
    )

    agent_id: Literal[
        "timeplan",
        "lokal-booking-drammen",
        "job-agent",
        "oda",
    ] | None = None


class DocumentSourceResponse(BaseModel):
    file_name: str
    chunk_index: int
    page_number: int | None
    similarity: float


class WebSourceResponse(BaseModel):
    title: str
    url: str


class ChatResponse(BaseModel):
    response: str
    conversation_id: str
    sources: list[DocumentSourceResponse]
    web_sources: list[WebSourceResponse]


class AgentToolExecutionResponse(BaseModel):
    name: str
    arguments: dict[str, Any]


class AgentChatResponse(BaseModel):
    content: str
    rounds: int
    tools: list[AgentToolExecutionResponse]


class ConversationResponse(BaseModel):
    id: str
    created_at: str
    message_count: int
    first_message: str


class MessageResponse(BaseModel):
    role: str
    content: str


class MemoryCreateRequest(BaseModel):
    content: str = Field(
        min_length=1,
        max_length=5_000,
    )

    category: str = Field(
        default="general",
        min_length=1,
        max_length=100,
    )


class MemoryResponse(BaseModel):
    id: int
    category: str
    content: str
    created_at: str


class DeleteResponse(BaseModel):
    deleted: bool


class DocumentResponse(BaseModel):
    id: int
    file_name: str
    file_path: str
    chunk_count: int
    updated_at: str
    page_count: int | None
    file_size: int
    used_ocr: bool
    extraction_method: str
    ocr_pages: list[int]


class DocumentChunkResponse(BaseModel):
    chunk_index: int
    page_number: int | None
    content: str


class DocumentDetailResponse(DocumentResponse):
    chunks: list[DocumentChunkResponse]


class DocumentSearchResponse(BaseModel):
    file_name: str
    file_path: str
    chunk_index: int
    page_number: int | None
    content: str
    similarity: float


class DocumentIndexResult(BaseModel):
    file_name: str
    chunk_count: int
    status: str
    used_ocr: bool = False
    error: str | None = None


class DocumentUploadResponse(BaseModel):
    file_name: str
    file_size: int
    chunk_count: int
    status: str

class EgoReadRequest(BaseModel):
    url: str = Field(
        min_length=8,
        max_length=2_048,
    )
    full_page: bool = False
    task_name: str = Field(
        default="Local AI browser read",
        min_length=1,
        max_length=80,
    )


class EgoReadResponse(BaseModel):
    task_space_id: int
    page: str
    title: str
    url: str
    snapshot: str
