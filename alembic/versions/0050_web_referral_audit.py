"""Allow verified web referral audit entries without synthetic Telegram IDs."""
from alembic import op
import sqlalchemy as sa

revision = "0050_web_referral_audit"
down_revision = "0049_web_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "referral_events", "visitor_telegram_id", existing_type=sa.BigInteger(), nullable=True,
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM referral_events WHERE visitor_telegram_id IS NULL)")
    ).scalar():
        raise RuntimeError("Cannot downgrade without losing verified web referral audit records")
    op.alter_column(
        "referral_events", "visitor_telegram_id", existing_type=sa.BigInteger(), nullable=False,
    )
