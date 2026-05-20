from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from atrium.config import settings
import structlog
import os

logger = structlog.get_logger()

engine = None
async_session_factory: async_sessionmaker | None = None


async def init_db():
    global engine, async_session_factory
    if settings.db_driver == "sqlite":
        db_dir = os.path.dirname(settings.db_sqlite_path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)

    url = settings.effective_db_url
    logger.info("db_initializing", driver=settings.db_driver)

    connect_args = {}
    if settings.db_driver == "sqlite":
        connect_args = {"check_same_thread": False}

    engine = create_async_engine(
        url,
        echo=settings.db_echo,
        pool_size=settings.db_pool_size if settings.db_driver == "postgresql" else 1,
        max_overflow=settings.db_pool_overflow if settings.db_driver == "postgresql" else 0,
        connect_args=connect_args,
    )
    async_session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    if settings.db_auto_migrate:
        from alembic.config import Config
        from alembic import command
        alembic_cfg = Config("alembic.ini")
        command.upgrade(alembic_cfg, "head")
        logger.info("db_auto_migrated")


async def close_db():
    if engine:
        await engine.dispose()
        logger.info("db_disposed")
