"""Report named-reference rollout candidates; never write production recipes.

Run from repository root: python -m scripts.audit_named_trends [--details]
"""
from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter

from sqlalchemy import select, text

from app.db.admin_models import AdminTrend
from app.db.session import SessionFactory
from app.services.trend_reference_rollout import propose_named_references


async def audit(*, details: bool) -> dict:
    counts: Counter[str] = Counter()
    rows: list[dict] = []
    async with SessionFactory() as session:
        await session.execute(text("SET TRANSACTION READ ONLY"))
        items = (await session.execute(
            select(AdminTrend.id, AdminTrend.title, AdminTrend.payload, AdminTrend.updated_at)
            .where(AdminTrend.is_active.is_(True))
            .order_by(AdminTrend.id)
        )).all()
        for trend_id, title, payload, updated_at in items:
            status, schema = propose_named_references(title, payload or {})
            counts[status] += 1
            if details:
                rows.append({
                    "id": str(trend_id), "updated_at": updated_at.isoformat(),
                    "status": status, **({"proposed_schema": schema} if schema else {}),
                })
        await session.rollback()
    report: dict = {"active": len(items), "counts": dict(sorted(counts.items()))}
    if details:
        report["items"] = rows
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--details", action="store_true", help="Include IDs and neutral proposed schemas")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(audit(details=args.details)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
