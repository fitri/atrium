import structlog

logger = structlog.get_logger()


async def handle_message_completed(event_type: str, payload: dict):
    logger.info("message_completed", message_id=payload.get("message_id"))


async def handle_message_failed(event_type: str, payload: dict):
    logger.info("message_failed", message_id=payload.get("message_id"))


async def handle_user_registered(event_type: str, payload: dict):
    logger.info("user_registered", user_id=payload.get("user_id"))


async def handle_chat_created(event_type: str, payload: dict):
    logger.info("chat_created", chat_id=payload.get("chat_id"))


def register_handlers(worker):
    worker.register_dispatcher("message.created", handle_message_completed)
    worker.register_dispatcher("message.completed", handle_message_completed)
    worker.register_dispatcher("message.failed", handle_message_failed)
    worker.register_dispatcher("chat.created", handle_chat_created)
    worker.register_dispatcher("user.registered", handle_user_registered)
