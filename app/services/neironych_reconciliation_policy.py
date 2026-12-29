"""Validated total poll budget for accepted Neironych video jobs."""
from datetime import datetime, timezone
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.admin_models import AdminRuntimeSetting
from app.db.models import Generation
from app.services.happywan_contract import HAPPYWAN_MODEL

SETTING_KEY = "neironych_generation_reconciliation"
# Gateway contract: accepted processing budget, not HTTP timeout or storage TTL.
# Neironych app/infrastructure/config.py and generations/service.py; the Seedance
# reference example also bounds polling to 1800 seconds, reusing the same state.
VIDEO_PROCESSING_LIMIT_SECONDS = 1800
HAPPYWAN_PROCESSING_LIMIT_SECONDS = 7200
MIN_CONFIGURED_BUDGET_SECONDS = 3600


class NeironychReconciliationPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_age_seconds: int = Field(ge=MIN_CONFIGURED_BUDGET_SECONDS, le=604800, strict=True)
    revision: int = Field(default=1, ge=1, strict=True)


    def effective_max_age_seconds(self, model_id: str) -> int:
        return min(self.max_age_seconds, provider_processing_limit_seconds(model_id))


def provider_processing_limit_seconds(model_id: str) -> int:
    return HAPPYWAN_PROCESSING_LIMIT_SECONDS if model_id == HAPPYWAN_MODEL else VIDEO_PROCESSING_LIMIT_SECONDS


def provider_submitted_at(generation: Generation) -> datetime:
    raw = (generation.parameters or {}).get("_provider_submitted_at")
    if isinstance(raw, str):
        try:
            submitted = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return submitted.replace(tzinfo=timezone.utc) if submitted.tzinfo is None else submitted.astimezone(timezone.utc)
        except ValueError:
            pass
    return generation.created_at.replace(tzinfo=timezone.utc) if generation.created_at.tzinfo is None else generation.created_at.astimezone(timezone.utc)


async def configured_neironych_reconciliation(session: AsyncSession) -> NeironychReconciliationPolicy:
    row = await session.get(AdminRuntimeSetting, SETTING_KEY)
    if row is not None:
        return NeironychReconciliationPolicy.model_validate(row.value)
    return NeironychReconciliationPolicy(max_age_seconds=settings.neironych_generation_reconcile_max_age_seconds)
