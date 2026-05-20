import asyncio
import time
from enum import Enum
from dataclasses import dataclass
import structlog

logger = structlog.get_logger()


class State(str, Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreakerError(Exception):
    def __init__(self, name: str):
        super().__init__(f"Circuit '{name}' is OPEN")
        self.name = name


@dataclass
class CircuitBreaker:
    name: str
    failure_threshold: int = 5
    recovery_timeout_s: float = 30.0
    half_open_max_calls: int = 1

    _state: State = State.CLOSED
    _failure_count: int = 0
    _opened_at: float = 0.0
    _half_open_in_flight: int = 0

    def __post_init__(self):
        self._lock = asyncio.Lock()

    async def call(self, coro, *args, **kwargs):
        async with self._lock:
            if self._state == State.OPEN:
                if time.monotonic() - self._opened_at >= self.recovery_timeout_s:
                    self._state = State.HALF_OPEN
                    logger.info("circuit_half_open", name=self.name)
                else:
                    raise CircuitBreakerError(self.name)
            if self._state == State.HALF_OPEN:
                if self._half_open_in_flight >= self.half_open_max_calls:
                    raise CircuitBreakerError(self.name)
                self._half_open_in_flight += 1
                try:
                    result = await coro(*args, **kwargs)
                    self._on_success()
                    return result
                except Exception:
                    self._on_failure()
                    raise
                finally:
                    self._half_open_in_flight -= 1
            try:
                result = await coro(*args, **kwargs)
                self._on_success()
                return result
            except Exception:
                self._on_failure()
                raise

    def _on_success(self):
        self._failure_count = 0
        self._state = State.CLOSED
        self._opened_at = 0.0

    def _on_failure(self):
        self._failure_count += 1
        if self._failure_count >= self.failure_threshold:
            self._state = State.OPEN
            self._opened_at = time.monotonic()
            logger.warning("circuit_opened", name=self.name, failures=self._failure_count)

    @property
    def state(self) -> State:
        return self._state
