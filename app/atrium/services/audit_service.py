import json
from datetime import datetime, timezone
from atrium.db.models import AuditLogModel
from atrium.config import settings


class AuditService:
    @staticmethod
    async def log(session, user_id: str, action: str, resource_type: str, resource_id: str,
                  metadata: dict | None = None, ip_address: str | None = None, user_agent: str | None = None):
        if not settings.audit_log_enabled:
            return
        entry = AuditLogModel(
            user_id=user_id, action=action, resource_type=resource_type, resource_id=resource_id,
            metadata_json=json.dumps(metadata) if metadata else None,
            ip_address=ip_address, user_agent=user_agent,
            created_at=datetime.now(timezone.utc),
        )
        session.add(entry)
