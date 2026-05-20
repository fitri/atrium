from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from atrium.config import settings
from atrium.logging import setup_logging
from atrium.api.routes import health, auth, chats, messages, admin, prompts
from atrium.api.middleware import auth_middleware, trace_id_middleware
from atrium.db.session import init_db, close_db
from atrium.outbox.worker import OutboxWorker
from atrium.events.handlers import register_handlers
from atrium.observability.metrics import router as metrics_router
from atrium.llm.registry import register as llm_register
from atrium.llm.deepseek import DeepSeekProvider
from atrium.llm.openai_compat import OpenAICompatProvider

outbox_worker = OutboxWorker()


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging(settings.log_level)
    await init_db()

    if settings.llm_provider == "deepseek":
        llm_register(DeepSeekProvider(api_key=settings.deepseek_api_key, base_url=settings.deepseek_base_url))
    elif settings.llm_provider == "openai_compat":
        llm_register(OpenAICompatProvider(api_key=settings.openai_compat_api_key, base_url=settings.openai_compat_base_url))

    register_handlers(outbox_worker)
    await outbox_worker.start()

    yield

    await outbox_worker.stop()
    await close_db()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    lifespan=lifespan,
    docs_url="/docs" if settings.debug else None,
    redoc_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.middleware("http")(trace_id_middleware)
app.middleware("http")(auth_middleware)

app.include_router(health.router)
app.include_router(auth.router)
app.include_router(chats.router)
app.include_router(messages.router)
app.include_router(admin.router)
app.include_router(prompts.router)

if settings.metrics_enabled:
    app.include_router(metrics_router)
