from datetime import datetime, timezone


def outbox_payload(event_type: str, **kwargs) -> dict:
    return {"event_type": event_type, "timestamp": datetime.now(timezone.utc).isoformat(), "data": kwargs}
