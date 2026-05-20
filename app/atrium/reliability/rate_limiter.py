import time
import asyncio
from dataclasses import dataclass, field
import structlog

logger = structlog.get_logger()


class RateLimitExceeded(Exception):
    def __init__(self, retry_after_s: float):
        super().__init__(f"Rate limit exceeded. Retry after {retry_after_s:.0f}s")
        self.retry_after_s = retry_after_s


@dataclass
class BucketConfig:
    rate_per_second: float
    capacity: int


class InMemoryBucket:
    def __init__(self, config: BucketConfig):
        self.config = config
        self.tokens: float = float(config.capacity)
        self.last_refill: float = time.monotonic()
        self._lock = asyncio.Lock()

    async def consume(self, tokens: int = 1) -> bool:
        async with self._lock:
            self._refill()
            if self.tokens >= tokens:
                self.tokens -= tokens
                return True
            return False

    def _refill(self):
        now = time.monotonic()
        elapsed = now - self.last_refill
        self.tokens = min(self.config.capacity, self.tokens + elapsed * self.config.rate_per_second)
        self.last_refill = now

    @property
    def retry_after_s(self) -> float:
        if self.tokens >= 1:
            return 0.0
        return (1.0 - self.tokens) / self.config.rate_per_second


class RateLimiter:
    def __init__(self):
        self._buckets: dict[str, InMemoryBucket] = {}

    def get_bucket(self, key: str, config: BucketConfig) -> InMemoryBucket:
        if key not in self._buckets:
            self._buckets[key] = InMemoryBucket(config)
        return self._buckets[key]

    async def check(self, key: str, config: BucketConfig, tokens: int = 1) -> None:
        bucket = self.get_bucket(key, config)
        if not await bucket.consume(tokens):
            retry = bucket.retry_after_s
            raise RateLimitExceeded(retry)


rate_limiter = RateLimiter()

CHAT_SEND_CONFIG = BucketConfig(
    rate_per_second=20.0 / 60.0,
    capacity=5,
)

AUTH_CONFIG = BucketConfig(
    rate_per_second=10.0 / 60.0,
    capacity=3,
)
