from enum import StrEnum
from typing import Literal

from pydantic import BaseModel


class ComponentStatus(StrEnum):
    UP = "up"
    DOWN = "down"


class ComponentHealth(BaseModel):
    name: str
    status: ComponentStatus
    latency_ms: float
    error: str | None = None


class LivenessResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    components: list[ComponentHealth]
