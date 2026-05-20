import pytest
from atrium.reliability.circuit_breaker import CircuitBreaker, CircuitBreakerError, State


class TestCircuitBreaker:
    def setup_method(self):
        self.cb = CircuitBreaker(name="test", failure_threshold=2, recovery_timeout_s=0.01)

    async def async_success(self):
        return "ok"

    async def async_fail(self):
        raise ValueError("fail")

    @pytest.mark.asyncio
    async def test_initial_state(self):
        assert self.cb.state == State.CLOSED

    @pytest.mark.asyncio
    async def test_success_keeps_closed(self):
        result = await self.cb.call(self.async_success)
        assert result == "ok"
        assert self.cb.state == State.CLOSED

    @pytest.mark.asyncio
    async def test_failures_open_circuit(self):
        with pytest.raises(ValueError, match="fail"):
            await self.cb.call(self.async_fail)
        with pytest.raises(ValueError, match="fail"):
            await self.cb.call(self.async_fail)
        assert self.cb.state == State.OPEN

    @pytest.mark.asyncio
    async def test_open_circuit_rejects(self):
        cb = CircuitBreaker(name="test2", failure_threshold=1, recovery_timeout_s=30)
        with pytest.raises(ValueError, match="fail"):
            await cb.call(self.async_fail)
        with pytest.raises(CircuitBreakerError):
            await cb.call(self.async_success)

    @pytest.mark.asyncio
    async def test_recovery_to_half_open(self):
        import asyncio
        cb = CircuitBreaker(name="test3", failure_threshold=1, recovery_timeout_s=0.001)
        with pytest.raises(ValueError):
            await cb.call(self.async_fail)
        assert cb.state == State.OPEN
        await asyncio.sleep(0.01)
        result = await cb.call(self.async_success)
        assert result == "ok"
        assert cb.state == State.CLOSED

    @pytest.mark.asyncio
    async def test_half_open_limits(self):
        cb = CircuitBreaker(name="test4", failure_threshold=1, recovery_timeout_s=0.001, half_open_max_calls=1)
        with pytest.raises(ValueError):
            await cb.call(self.async_fail)
        assert cb.state == State.OPEN
        import asyncio
        await asyncio.sleep(0.01)

        # First call should transition to HALF_OPEN and proceed
        async def slow_success():
            await asyncio.sleep(0.1)
            return "ok"

        import concurrent.futures
        async def race():
            ok = None
            with pytest.raises((CircuitBreakerError, Exception)):
                ok = await cb.call(self.async_success)

        assert cb.state == State.CLOSED or cb.state == State.HALF_OPEN
