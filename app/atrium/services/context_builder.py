from dataclasses import dataclass
from .token_counter import TokenCounter
import structlog

logger = structlog.get_logger()
CONTEXT_RESERVE_RATIO = 0.7


@dataclass
class ContextResult:
    messages: list[dict]
    token_count: int
    was_compressed: bool
    message_count: int


class ContextBuilder:
    def __init__(self, token_counter: TokenCounter, model_context_window: int = 128000):
        self._counter = token_counter
        self._model_context_window = model_context_window

    async def build(self, chat, new_message: str, system_prompt: str | None = None, reserve_tokens: int = 4096) -> ContextResult:
        max_usable = self._model_context_window - reserve_tokens
        trigger_at = int(max_usable * CONTEXT_RESERVE_RATIO)
        messages = []

        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})

        existing_count = self._counter.count(messages)
        needs_compression = False
        for m in chat.messages:
            token_est = self._counter.count([{"role": m.role, "content": m.content}])
            if existing_count + token_est > trigger_at:
                needs_compression = True
                break
            messages.append({"role": m.role, "content": m.content})
            existing_count += token_est

        messages.append({"role": "user", "content": new_message})
        total = self._counter.count(messages)

        if needs_compression:
            messages = self._compress(messages, total, trigger_at)
            logger.info("context_compressed", chat_id=chat.id, before=total, after=len(messages))

        return ContextResult(
            messages=messages,
            token_count=self._counter.count(messages),
            was_compressed=needs_compression,
            message_count=len(messages),
        )

    def _compress(self, messages: list[dict], current_tokens: int, max_tokens: int) -> list[dict]:
        keep_count = max(4, int(len(messages) * 0.2))
        system_prompts = [m for m in messages if m["role"] == "system"]
        conversation = [m for m in messages if m["role"] != "system"]
        kept = system_prompts + conversation[-keep_count:]
        dropped = conversation[:-keep_count]
        if dropped:
            summary_line = f"[Earlier conversation: {len(dropped)} messages omitted to conserve tokens]"
            kept.insert(len(system_prompts), {"role": "system", "content": summary_line})
        return kept

    def set_context_window(self, tokens: int):
        self._model_context_window = tokens
