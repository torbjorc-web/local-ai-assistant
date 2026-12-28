import json
import os
import secrets
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import (
    Depends,
    FastAPI,
    File,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, StrictBool

from src.agent_loop import (
    AgentLoopError,
    AgentModelError,
    AgentPermissionError,
    AgentToolError,
)
from src.auth import (
    get_authenticated_session,
    router as auth_router,
)
from src.config import (
    DOCUMENTS_PATH,
    MAX_UPLOAD_SIZE,
    PROJECT_ROOT,
    SUPPORTED_DOCUMENT_EXTENSIONS,
    job_agent_configured,
    job_agent_enabled,
)
from src.chatbot import AgentUnavailableError, Chatbot
from src.job_agent import (
    create_job_agent_runtime,
    get_job_database_path,
)
from src.job_approval import (
    CONFIRMATION_TOKEN_TTL_SECONDS,
    InvalidJobApprovalConfirmation,
    JobApprovalQueue,
    JobApprovalStorageError,
    create_job_approval_queue,
)
from src.gateway_broker_api import router as gateway_broker_router
from src.schemas import (
    AgentChatRequest,
    AgentChatResponse,
    AgentToolExecutionResponse,
    ChatRequest,
    ChatResponse,
    ConversationResponse,
    DeleteResponse,
    DocumentDetailResponse,
    DocumentIndexResult,
    DocumentResponse,
    DocumentSearchResponse,
    DocumentSourceResponse,
    DocumentUploadResponse,
    EgoReadRequest,
    EgoReadResponse,
    HealthResponse,
    MemoryCreateRequest,
    MemoryResponse,
    MessageResponse,
    WebSourceResponse,
)


from src.services import (
    EgoBrowserError,
    EgoBrowserService,
    EgoBrowserUnavailableError,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = PROJECT_ROOT / "web"
JOB_APPROVAL_ACTION = "approve_job_proposal"


class JobApprovalConfirmationRequest(BaseModel):
    confirmed: StrictBool
    confirm_possible_repost: StrictBool = False


class JobApprovalRequest(BaseModel):
    confirmation_token: str | None = None


app = FastAPI(
    title="Local AI Assistant API",
    description=(
        "Local AI assistant API with persistent memory, "
        "hybrid retrieval, document RAG, PDF support, "
        "and OCR."
    ),
    version="0.1.0",
)


@app.exception_handler(RequestValidationError)
async def redact_login_validation_errors(request: Request, error: RequestValidationError):
    if request.url.path == "/auth/login":
        return JSONResponse(
            status_code=422,
            content={"detail": "Invalid login request."},
        )
    return await request_validation_exception_handler(request, error)


def _valid_origin(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme in {"http", "https"}
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and not parsed.path
            and not parsed.query
            and not parsed.fragment
            and value == f"{parsed.scheme}://{parsed.netloc}"
            and not any(character.isspace() or character in "*\\" for character in value)
            and not parsed.netloc.endswith(":")
            and (parsed.port is None or 1 <= parsed.port <= 65535)
        )
    except ValueError:
        return False


@app.middleware("http")
async def require_session(request: Request, call_next):
    path = request.url.path
    public_paths = {
        "/",
        "/health",
        "/auth/login",
        "/auth/session",
        "/auth/logout",
        "/web-assets/app.js",
        "/web-assets/styles.css",
    }
    if path not in public_paths:
        try:
            get_authenticated_session(request)
        except HTTPException as error:
            return JSONResponse(status_code=error.status_code, content={"detail": error.detail})
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        configured = os.getenv("AUTH_TRUSTED_ORIGINS", "")
        origins = [origin.strip() for origin in configured.split(",")]
        if not origins or any(not _valid_origin(origin) for origin in origins):
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"detail": "Trusted origins are not configured."},
            )
        supplied = request.headers.getlist("origin")
        if len(supplied) != 1 or supplied[0] not in origins:
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "Origin is not permitted."},
            )
    return await call_next(request)


app.include_router(auth_router)
app.include_router(gateway_broker_router)

app.mount(
    "/web-assets",
    StaticFiles(
        directory=WEB_DIR,
    ),
    name="web-assets",
)


def get_chatbot(
    job_agent_runtime=None,
) -> Chatbot:
    """
    Dependency used by the API.

    A new Chatbot instance is created for each request.
    Persistent state is loaded from SQLite.
    """
    if not job_agent_enabled() and job_agent_runtime is not None:
        raise ValueError("JOB_AGENT_ENABLED is false; runtime injection is not allowed")
    if job_agent_runtime is None and job_agent_configured():
        job_agent_runtime = create_job_agent_runtime()

    return Chatbot(
        project_root=PROJECT_ROOT,
        job_agent_runtime=job_agent_runtime,
    )


ChatbotDependency = Annotated[
    Chatbot,
    Depends(get_chatbot),
]


def _require_job_approval_authentication(
    request: Request,
    api_key: str | None,
) -> str:
    _, session_hash = get_authenticated_session(request)
    expected_key = os.getenv("JOB_APPROVAL_API_KEY")

    if (
        not expected_key
        or not api_key
        or not secrets.compare_digest(
            api_key.encode("utf-8"),
            expected_key.encode("utf-8"),
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    return session_hash


def _get_job_approval_queue() -> JobApprovalQueue:
    if not job_agent_enabled():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Job approval queue is unavailable.",
        )
    queue = getattr(app.state, "job_approval_queue", None)
    if queue is not None:
        return queue

    try:
        db_path = get_job_database_path()
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Job approval queue is unavailable.",
        ) from error

    try:
        queue = create_job_approval_queue(db_path) or JobApprovalQueue(
            db_path=db_path
        )
    except JobApprovalStorageError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Job approval queue is unavailable.",
        ) from error
    app.state.job_approval_queue = queue
    return queue


@app.get("/job-agent/readiness")
async def job_agent_readiness():
    if not job_agent_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="JobAgent runtime is unavailable.",
        )
    runtime = create_job_agent_runtime()
    if runtime is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="JobAgent runtime is unavailable.",
        )

    return await runtime.readiness()


@app.post(
    "/job-approvals/{proposal_id}/approve",
    tags=["JobAgent"],
)
async def approve_job_proposal(
    proposal_id: str,
    request: Request,
    approval: JobApprovalRequest | None = None,
    x_job_approval_key: str | None = Header(
        default=None,
        alias="X-Job-Approval-Key",
    ),
):
    session_hash = _require_job_approval_authentication(
        request,
        x_job_approval_key,
    )
    if approval is None or not approval.confirmation_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Explicit approval required.",
        )

    queue = _get_job_approval_queue()
    try:
        return queue.approve_with_confirmation(
            proposal_id=proposal_id,
            confirmation_token=approval.confirmation_token,
            session_hash=session_hash,
            action=JOB_APPROVAL_ACTION,
        )
    except InvalidJobApprovalConfirmation as error:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or expired confirmation.",
        ) from error
    except ValueError as error:
        if str(error) in {
            "proposal not found",
            "job not found",
        }:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Approval proposal not found.",
            ) from error
        if str(error) in {
            "proposal already approved",
            "job already exists",
            "job already applied",
        }:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Approval proposal is no longer available.",
            ) from error
        raise


@app.post(
    "/job-approvals/{proposal_id}/confirmation",
    tags=["JobAgent"],
)
async def confirm_job_proposal(
    proposal_id: str,
    request: Request,
    confirmation: JobApprovalConfirmationRequest,
    x_job_approval_key: str | None = Header(
        default=None,
        alias="X-Job-Approval-Key",
    ),
):
    session_hash = _require_job_approval_authentication(
        request,
        x_job_approval_key,
    )
    if confirmation.confirmed is not True:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Explicit confirmation is required.",
        )

    queue = _get_job_approval_queue()
    try:
        token = queue.issue_confirmation_token(
            proposal_id=proposal_id,
            session_hash=session_hash,
            action=JOB_APPROVAL_ACTION,
            repost_acknowledged=confirmation.confirm_possible_repost is True,
        )
    except ValueError as error:
        if str(error) == "proposal not found":
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Approval proposal not found.",
            ) from error
        if str(error) == "additional confirmation required":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Possible repost: additional confirmation required.",
            ) from error
        if str(error) in {
            "proposal already approved",
            "proposal data was modified",
        }:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Approval proposal is no longer available.",
            ) from error
        raise

    return {
        "proposal_id": proposal_id,
        "confirmation_token": token,
        "expires_in": CONFIRMATION_TOKEN_TTL_SECONDS,
    }


@app.get(
    "/",
    include_in_schema=False,
)
def web_interface():
    return FileResponse(
        WEB_DIR / "index.html"
    )


@app.get(
    "/health",
    response_model=HealthResponse,
    tags=["System"],
)
def health():
    return {
        "status": "ok",
        "application": "Local AI Assistant",
    }


@app.post(
    "/ego/read",
    response_model=EgoReadResponse,
    tags=["Ego Browser"],
)
async def ego_read(request: EgoReadRequest) -> EgoReadResponse:
    try:
        async with EgoBrowserService() as ego:
            result = await ego.read_page(
                request.url,
                full_page=request.full_page,
                task_name=request.task_name,
            )
    except EgoBrowserUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except EgoBrowserError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    return EgoReadResponse(
        task_space_id=result.task_space_id,
        page=result.page,
        title=result.title,
        url=result.url,
        snapshot=result.snapshot,
    )


@app.post(
    "/chat",
    response_model=ChatResponse,
    tags=["Chat"],
)
def chat(
    request: ChatRequest,
    chatbot: ChatbotDependency,
):
    message = request.message.strip()

    if not message:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Message cannot be empty.",
        )

    chatbot.set_web_enabled(
        request.web_enabled
    )

    if request.conversation_id is not None:
        loaded = chatbot.load_conversation(
            request.conversation_id
        )

        if not loaded:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found.",
            )

    try:
        response = chatbot.chat(message)

    except Exception as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "The local AI service could not "
                f"complete the request: {error}"
            ),
        ) from error

    sources = [
        DocumentSourceResponse(
            file_name=source["file_name"],
            chunk_index=source["chunk_index"],
            page_number=source.get("page_number"),
            similarity=source["similarity"],
        )
        for source in chatbot.last_document_sources
    ]

    web_sources = [
        WebSourceResponse(
            title=source["title"],
            url=source["url"],
        )
        for source in chatbot.last_web_sources
    ]

    return ChatResponse(
        response=response,
        conversation_id=chatbot.conversation_id,
        sources=sources,
        web_sources=web_sources,
    )


@app.post(
    "/agent/chat",
    response_model=AgentChatResponse,
    tags=["Agent"],
)
async def agent_chat(
    request: AgentChatRequest,
    chatbot: ChatbotDependency,
) -> AgentChatResponse:
    try:
        if request.agent_id is None:
            result = await chatbot.agent_chat(request.message)
        else:
            result = await chatbot.agent_chat(
                request.message,
                agent_id=request.agent_id,
            )
    except AgentUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except AgentModelError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Agent model is unavailable.",
        ) from exc
    except AgentToolError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Agent tool execution failed.",
        ) from exc
    except AgentPermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Agent tool is not permitted.",
        ) from exc
    except AgentLoopError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Agent request could not be completed.",
        ) from exc

    return AgentChatResponse(
        content=result.content,
        rounds=result.rounds,
        tools=[
            AgentToolExecutionResponse(
                name=item.name,
                arguments=item.arguments,
            )
            for item in result.tool_executions
        ],
    )


@app.post(
    "/chat/stream",
    tags=["Chat"],
)
def chat_stream(
    request: ChatRequest,
    chatbot: ChatbotDependency,
):
    message = request.message.strip()

    if not message:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Message cannot be empty.",
        )

    chatbot.set_web_enabled(
        request.web_enabled
    )

    if request.conversation_id is not None:
        loaded = chatbot.load_conversation(
            request.conversation_id
        )

        if not loaded:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found.",
            )

    def event_stream():
        try:
            for content in chatbot.chat_stream(message):
                yield (
                    json.dumps(
                        {
                            "type": "chunk",
                            "content": content,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except Exception as error:
            yield (
                json.dumps(
                    {
                        "type": "error",
                        "conversation_id": chatbot.conversation_id,
                        "detail": (
                            "The local AI service could "
                            f"not complete the request: {error}"
                        ),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            return

        sources = [
            {
                "file_name": source["file_name"],
                "chunk_index": source["chunk_index"],
                "page_number": source.get("page_number"),
                "similarity": source["similarity"],
            }
            for source in chatbot.last_document_sources
        ]
        web_sources = [
            {
                "title": source["title"],
                "url": source["url"],
            }
            for source in chatbot.last_web_sources
        ]
        yield (
            json.dumps(
                {
                    "type": "done",
                    "conversation_id": chatbot.conversation_id,
                    "sources": sources,
                    "web_sources": web_sources,
                },
                ensure_ascii=False,
            )
            + "\n"
        )

    return StreamingResponse(
        event_stream(),
        media_type="application/x-ndjson",
    )


@app.get(
    "/conversations",
    response_model=list[ConversationResponse],
    tags=["Conversations"],
)
def list_conversations(
    chatbot: ChatbotDependency,
):
    rows = chatbot.list_conversations()

    return [
        ConversationResponse(
            id=conversation_id,
            created_at=created_at,
            message_count=message_count,
            first_message=first_message,
        )
        for (
            conversation_id,
            created_at,
            message_count,
            first_message,
        ) in rows
    ]


@app.get(
    "/conversations/{conversation_id}/messages",
    response_model=list[MessageResponse],
    tags=["Conversations"],
)
def get_conversation_messages(
    conversation_id: str,
    chatbot: ChatbotDependency,
):
    if not chatbot.memory.conversation_exists(
        conversation_id
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )

    messages = chatbot.memory.load_messages(
        conversation_id
    )

    return [
        MessageResponse(
            role=message["role"],
            content=message["content"],
        )
        for message in messages
    ]


@app.post(
    "/conversations/cleanup",
    response_model=dict[str, int],
    tags=["Conversations"],
)
def cleanup_conversations(
    chatbot: ChatbotDependency,
):
    deleted_count = (
        chatbot.cleanup_empty_conversations()
    )

    return {
        "deleted_count": deleted_count,
    }


@app.get(
    "/memories",
    response_model=list[MemoryResponse],
    tags=["Memory"],
)
def list_memories(
    chatbot: ChatbotDependency,
):
    rows = chatbot.list_memories()

    return [
        MemoryResponse(
            id=memory_id,
            category=category,
            content=content,
            created_at=created_at,
        )
        for (
            memory_id,
            category,
            content,
            created_at,
        ) in rows
    ]


@app.post(
    "/memories",
    response_model=dict[str, bool],
    status_code=status.HTTP_201_CREATED,
    tags=["Memory"],
)
def create_memory(
    request: MemoryCreateRequest,
    chatbot: ChatbotDependency,
):
    try:
        saved = chatbot.remember(
            content=request.content.strip(),
            category=request.category.strip(),
        )

    except Exception as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "The memory embedding could not "
                f"be created: {error}"
            ),
        ) from error

    if not saved:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This memory already exists.",
        )

    return {
        "saved": True,
    }


@app.delete(
    "/memories/{memory_id}",
    response_model=DeleteResponse,
    tags=["Memory"],
)
def delete_memory(
    memory_id: int,
    chatbot: ChatbotDependency,
):
    deleted = chatbot.forget(memory_id)

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Memory not found.",
        )

    return DeleteResponse(
        deleted=True,
    )


@app.get(
    "/documents",
    response_model=list[DocumentResponse],
    tags=["Documents"],
)
def list_documents(
    chatbot: ChatbotDependency,
):
    rows = chatbot.list_documents()

    return [
        DocumentResponse(
            id=document_id,
            file_name=file_name,
            file_path=file_path,
            chunk_count=chunk_count,
            updated_at=updated_at,
            page_count=page_count,
            file_size=file_size,
            used_ocr=bool(used_ocr),
            extraction_method=extraction_method,
            ocr_pages=json.loads(ocr_pages),
        )
        for (
            document_id,
            file_name,
            file_path,
            chunk_count,
            updated_at,
            page_count,
            file_size,
            used_ocr,
            extraction_method,
            ocr_pages,
        ) in rows
    ]


@app.post(
    "/documents/index",
    response_model=list[DocumentIndexResult],
    tags=["Documents"],
)
def index_documents(
    chatbot: ChatbotDependency,
):
    try:
        results = chatbot.index_documents()

    except Exception as error:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                "Document indexing failed: "
                f"{error}"
            ),
        ) from error

    return [
        DocumentIndexResult(
            file_name=result["file_name"],
            chunk_count=result["chunk_count"],
            status=result["status"],
            used_ocr=result.get(
                "used_ocr",
                False,
            ),
            error=result.get("error"),
        )
        for result in results
    ]


@app.get(
    "/documents/search",
    response_model=list[DocumentSearchResponse],
    tags=["Documents"],
)
def search_documents(
    query: Annotated[
        str,
        Query(
            min_length=1,
            max_length=5_000,
        ),
    ],
    chatbot: ChatbotDependency,
):
    try:
        results = chatbot.search_documents(
            query.strip()
        )

    except Exception as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Document retrieval failed: "
                f"{error}"
            ),
        ) from error

    return [
        DocumentSearchResponse(
            file_name=result["file_name"],
            file_path=result["file_path"],
            chunk_index=result["chunk_index"],
            page_number=result.get("page_number"),
            content=result["content"],
            similarity=result["similarity"],
        )
        for result in results
    ]


@app.get(
    "/documents/{document_id}",
    response_model=DocumentDetailResponse,
    tags=["Documents"],
)
def get_document(
    document_id: int,
    chatbot: ChatbotDependency,
):
    document = chatbot.get_document(document_id)

    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    return DocumentDetailResponse(**document)


@app.delete(
    "/documents/{document_id}",
    response_model=DeleteResponse,
    tags=["Documents"],
)
def delete_document(
    document_id: int,
    chatbot: ChatbotDependency,
):
    deleted = chatbot.delete_document(
        document_id
    )

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    return DeleteResponse(
        deleted=True,
    )


@app.post(
    "/documents/upload",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Documents"],
)
async def upload_document(
    file: Annotated[
        UploadFile,
        File(...),
    ],
    chatbot: ChatbotDependency,
):
    original_name = (
        file.filename
        or ""
    ).strip()

    if not original_name:
        raise HTTPException(
            status_code=(
                status.HTTP_422_UNPROCESSABLE_ENTITY
            ),
            detail="File name is missing.",
        )

    normalized_name = original_name.replace(
        "\\",
        "/",
    )

    safe_name = normalized_name.split("/")[-1]

    if (
        not safe_name
        or safe_name in {".", ".."}
        or "\x00" in safe_name
    ):
        raise HTTPException(
            status_code=(
                status.HTTP_422_UNPROCESSABLE_ENTITY
            ),
            detail="Invalid file name.",
        )

    extension = Path(
        safe_name
    ).suffix.lower()

    if extension not in (
        SUPPORTED_DOCUMENT_EXTENSIONS
    ):
        supported = ", ".join(
            sorted(
                SUPPORTED_DOCUMENT_EXTENSIONS
            )
        )

        raise HTTPException(
            status_code=(
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
            ),
            detail=(
                "Unsupported document type. "
                f"Supported types: {supported}"
            ),
        )

    DOCUMENTS_PATH.mkdir(
        parents=True,
        exist_ok=True,
    )

    destination = (
        DOCUMENTS_PATH / safe_name
    )

    if destination.exists():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "A document with this file name "
                "already exists."
            ),
        )

    temporary_destination = (
        DOCUMENTS_PATH
        / f".{safe_name}.uploading"
    )

    total_size = 0

    try:
        with temporary_destination.open(
            "wb"
        ) as output_file:
            while True:
                chunk = await file.read(
                    1024 * 1024
                )

                if not chunk:
                    break

                total_size += len(chunk)

                if total_size > MAX_UPLOAD_SIZE:
                    raise HTTPException(
                        status_code=(
                            status.HTTP_413_CONTENT_TOO_LARGE
                        ),
                        detail=(
                            "The uploaded file is "
                            "larger than the allowed limit."
                        ),
                    )

                output_file.write(chunk)

        if total_size == 0:
            raise HTTPException(
                status_code=(
                    status.HTTP_422_UNPROCESSABLE_ENTITY
                ),
                detail="The uploaded file is empty.",
            )

        temporary_destination.replace(
            destination
        )

        try:
            chunk_count = (
                chatbot.index_document(
                    destination
                )
            )

        except Exception as error:
            destination.unlink(
                missing_ok=True
            )

            raise HTTPException(
                status_code=(
                    status.HTTP_422_UNPROCESSABLE_ENTITY
                ),
                detail=(
                    "The document was uploaded, "
                    "but indexing failed: "
                    f"{error}"
                ),
            ) from error

        return DocumentUploadResponse(
            file_name=safe_name,
            file_size=total_size,
            chunk_count=chunk_count,
            status="indexed",
        )

    finally:
        await file.close()

        temporary_destination.unlink(
            missing_ok=True
        )
