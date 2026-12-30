import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from src.config import gateway_broker_enabled
from src.gateway_broker_client import GatewayBrokerClient, GatewayBrokerError


_LOGGER = logging.getLogger(__name__)
router = APIRouter(prefix="/gateway-broker", tags=["Gateway Broker"])


class PublicSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=200)

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        if not value.strip() or any(
            ord(character) < 32 or ord(character) == 127 for character in value
        ):
            raise ValueError("GitHub search query is invalid")
        return value


@router.get("/synthetic-health")
def synthetic_gateway_health():
    if not gateway_broker_enabled():
        return JSONResponse(
            status_code=503,
            content={
                "status": "disabled",
                "code": "feature_disabled",
                "message": "Gateway Broker integration is disabled.",
            },
        )

    try:
        healthy = GatewayBrokerClient().synthetic_health()
    except GatewayBrokerError as error:
        _LOGGER.warning("Gateway Broker health request failed: %s", error.code)
        return JSONResponse(
            status_code=503,
            content={
                "status": "error",
                "code": error.code,
                "message": "Gateway Broker is unavailable or returned an invalid response.",
            },
        )

    return {
        "status": "ok" if healthy else "unhealthy",
        "operation_id": "synthetic.health",
        "healthy": healthy,
    }


@router.post("/github/public-search")
def github_public_search(request: PublicSearchRequest):
    if not gateway_broker_enabled():
        return JSONResponse(
            status_code=503,
            content={
                "status": "disabled",
                "code": "feature_disabled",
                "message": "Gateway Broker integration is disabled.",
            },
        )

    try:
        result = GatewayBrokerClient().public_search(request.query)
    except GatewayBrokerError as error:
        error_code = error.code.lower()
        _LOGGER.warning("Gateway Broker search request failed: %s", error_code)
        return JSONResponse(
            status_code=503,
            content={
                "status": "error",
                "code": error_code,
                "message": "Gateway Broker is unavailable or returned an invalid response.",
            },
        )

    return {
        "status": "ok",
        "operation_id": "github.public_search",
        "result": result,
    }
