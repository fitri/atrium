import pytest
from atrium.reliability.retry import with_retry


class TestWithRetry:
    @pytest.mark.asyncio
    async def test_success_first_try(self):
        call_count = 0

        @with_retry(max_attempts=3, base_delay=0.001)
        async def succeed():
            nonlocal call_count
            call_count += 1
            return "ok"

        result = await succeed()
        assert result == "ok"
        assert call_count == 1

    @pytest.mark.asyncio
    async def test_retries_on_failure(self):
        call_count = 0

        @with_retry(max_attempts=3, base_delay=0.001)
        async def fail_twice():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise ValueError("fail")
            return "ok"

        result = await fail_twice()
        assert result == "ok"
        assert call_count == 3

    @pytest.mark.asyncio
    async def test_raises_after_max_attempts(self):
        @with_retry(max_attempts=2, base_delay=0.001)
        async def always_fail():
            raise ValueError("always fail")

        with pytest.raises(ValueError):
            await always_fail()
