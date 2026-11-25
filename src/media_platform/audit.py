import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.models import AuditEvent


def audit(
    session: AsyncSession,
    action: str,
    actor: uuid.UUID | None = None,
    target: uuid.UUID | None = None,
    **details: Any,
) -> None:
    # Only explicit application fields are accepted at call sites. Never pass request bodies.
    session.add(
        AuditEvent(
            action=action,
            actor_id=actor,
            target_id=str(target) if target else None,
            details=details,
        )
    )
