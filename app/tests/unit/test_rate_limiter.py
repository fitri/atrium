import pytest
from atrium.reliability.rate_limiter import (
    RateLimiter, BucketConfig, InMemoryBucket, RateLimitExceeded,
    CHAT_SEND_CONFIG, AUTH_CONFIG,
)


class TestInMemoryBucket:
    @pytest.mark.asyncio
    async def test_initial_capacity(self):
        bucket = InMemoryBucket(BucketConfig(rate_per_second=1.0, capacity=5))
        assert await bucket.consume(5) is True
        assert await bucket.consume(1) is False

    @pytest.mark.asyncio
    async def test_no_tokens_returns_false(self):
        bucket = InMemoryBucket(BucketConfig(rate_per_second=0.0, capacity=0))
        assert await bucket.consume(1) is False


class TestRateLimiter:
    @pytest.mark.asyncio
    async def test_check_allows_within_limit(self):
        limiter = RateLimiter()
        config = BucketConfig(rate_per_second=100.0, capacity=10)
        await limiter.check("test:key", config, 5)

    @pytest.mark.asyncio
    async def test_check_raises_on_exceed(self):
        limiter = RateLimiter()
        config = BucketConfig(rate_per_second=0.0, capacity=0)
        with pytest.raises(RateLimitExceeded):
            await limiter.check("test:key2", config, 1)

    @pytest.mark.asyncio
    async def test_same_key_same_bucket(self):
        limiter = RateLimiter()
        config = BucketConfig(rate_per_second=100.0, capacity=5)
        await limiter.check("test:key3", config, 3)
        b1 = limiter.get_bucket("test:key3", config)
        b2 = limiter.get_bucket("test:key3", config)
        assert b1 is b2


def test_chat_send_config():
    assert CHAT_SEND_CONFIG.capacity == 5
    assert CHAT_SEND_CONFIG.rate_per_second == 20.0 / 60.0


def test_auth_config():
    assert AUTH_CONFIG.capacity == 3
    assert AUTH_CONFIG.rate_per_second == 10.0 / 60.0
