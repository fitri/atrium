try:
    from prometheus_client import Counter, Histogram, Gauge, generate_latest
    _METRICS_AVAILABLE = True
except ImportError:
    _METRICS_AVAILABLE = False

from fastapi import APIRouter, Response

router = APIRouter(tags=["metrics"])

if _METRICS_AVAILABLE:
    http_requests = Counter("atrium_http_requests_total", "Total HTTP requests", ["method", "path", "status"])
    llm_calls = Counter("atrium_llm_calls_total", "Total LLM calls", ["provider", "model", "status"])
    llm_tokens = Counter("atrium_llm_tokens_total", "Total LLM tokens", ["provider", "model", "type"])
    llm_latency = Histogram("atrium_llm_latency_seconds", "LLM call latency", ["provider", "model"])
    circuit_state = Gauge("atrium_circuit_breaker_state", "CB state (0=closed, 1=open, 2=half_open)", ["name"])
    outbox_lag = Gauge("atrium_outbox_lag_seconds", "Oldest pending event lag", ["aggregate_type"])

    @router.get("/metrics")
    async def metrics():
        return Response(content=generate_latest(), media_type="text/plain; version=0.0.4")
else:
    @router.get("/metrics")
    async def metrics():
        return Response(content="# prometheus-client not installed\n", media_type="text/plain")
