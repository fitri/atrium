import asyncio
import random
from functools import wraps


def with_retry(max_attempts: int = 3, base_delay: float = 1.0, multiplier: float = 2.0):
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            last_exc = None
            for attempt in range(max_attempts):
                try:
                    return await func(*args, **kwargs)
                except Exception as e:
                    last_exc = e
                    if attempt == max_attempts - 1:
                        raise
                    delay = base_delay * (multiplier ** attempt)
                    jitter = random.uniform(0, delay * 0.5)
                    await asyncio.sleep(delay + jitter)
            raise last_exc
        return wrapper
    return decorator
