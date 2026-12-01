"""Validated database-backed email code issuance policy."""
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.admin_models import AdminRuntimeSetting

SETTING_KEY = "email_auth_limits"


class EmailAuthPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    network_limit: int = Field(default=15, ge=1, le=10000, strict=True)
    window_seconds: int = Field(default=3600, ge=60, le=86400, strict=True)
    cooldown_seconds: int = Field(default=75, ge=30, le=600, strict=True)
    revision: int = Field(default=1, ge=1, strict=True)


async def configured_email_auth(session: AsyncSession) -> EmailAuthPolicy:
    row = await session.get(AdminRuntimeSetting, SETTING_KEY)
    return EmailAuthPolicy.model_validate(row.value) if row is not None else EmailAuthPolicy()
