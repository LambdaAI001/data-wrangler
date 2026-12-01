"""Aggregates all v1 feature routers."""

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user
from app.api.v1 import artifacts, conversations, datasets, workspaces

# Authentication is enforced here, for every v1 route, so a new endpoint cannot
# accidentally be public.
api_router = APIRouter(dependencies=[Depends(get_current_user)])
api_router.include_router(workspaces.router)
api_router.include_router(datasets.router)
api_router.include_router(conversations.router)
api_router.include_router(artifacts.router)
