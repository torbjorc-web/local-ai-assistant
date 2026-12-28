import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from src.config import gateway_broker_enabled
from src.gateway_broker_client import GatewayBrokerClient, GatewayBrokerError


_LOGGER = logging.getLogger(__name__)
router = APIRouter(prefix="/gateway-broker", tags=["Gateway Broker"])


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
