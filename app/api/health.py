"""Liveness and readiness probes (unversioned, for load balancers and Kubernetes)."""

from fastapi import APIRouter, Response, status

from app.api.deps import HealthCheckerDep
from app.schemas.health import LivenessResponse, ReadinessResponse

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live", response_model=LivenessResponse)
async def liveness() -> LivenessResponse:
    """The process is up. Never checks dependencies, so a database outage won't restart pods."""
    return LivenessResponse()


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse}},
)
async def readiness(response: Response, checker: HealthCheckerDep) -> ReadinessResponse:
    """All dependencies are reachable, so the instance can receive traffic."""
    result = await checker.run()
    if result.status != "ready":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return result
