"""Aggregates all v1 feature routers."""

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user, limit_requests
from app.api.v1 import (
    admin,
    artifacts,
    connections,
    conversations,
    datasets,
    glossary,
    privacy,
    workspaces,
)

# Authentication and the general rate limit are enforced here, for every v1 route, so a
# new endpoint cannot accidentally be public or unlimited.
api_router = APIRouter(dependencies=[Depends(get_current_user), Depends(limit_requests)])
api_router.include_router(workspaces.router)
api_router.include_router(datasets.router)
api_router.include_router(connections.router)
api_router.include_router(glossary.router)
api_router.include_router(conversations.router)
api_router.include_router(artifacts.router)
api_router.include_router(privacy.router)
api_router.include_router(admin.router)
