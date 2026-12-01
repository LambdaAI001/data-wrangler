"""Aggregates all v1 feature routers."""

from fastapi import APIRouter

from app.api.v1 import artifacts, conversations, datasets

api_router = APIRouter()
api_router.include_router(datasets.router)
api_router.include_router(conversations.router)
api_router.include_router(artifacts.router)
