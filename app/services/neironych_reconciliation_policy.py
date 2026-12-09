"""Validated operator-controlled budget for accepted Neironych jobs."""
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.admin_models import AdminRuntimeSetting

SETTING_KEY = "neironych_generation_reconciliation"


class NeironychReconciliationPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_age_seconds: int = Field(ge=3600, le=604800, strict=True)
    revision: int = Field(default=1, ge=1, strict=True)


async def configured_neironych_reconciliation(session: AsyncSession) -> NeironychReconciliationPolicy:
    row = await session.get(AdminRuntimeSetting, SETTING_KEY)
    if row is not None:
        return NeironychReconciliationPolicy.model_validate(row.value)
    return NeironychReconciliationPolicy(max_age_seconds=settings.neironych_generation_reconcile_max_age_seconds)
