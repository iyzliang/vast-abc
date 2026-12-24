from fastapi import APIRouter

from . import models
from .api import router as practice_router
from .statistics import router as statistics_router

router = APIRouter()
router.include_router(practice_router)
router.include_router(statistics_router)

__all__ = ["models", "router"]
