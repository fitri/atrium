from fastapi import APIRouter
from atrium.config import settings

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz():
    return {"status": "ok"}


@router.get("/readyz")
async def readyz():
    try:
        from atrium.db.session import engine
        async with engine.connect() as conn:
            await conn.execute(engine.dialect.do_ping(None))
        return {"status": "ok", "checks": {"db": "ok"}}
    except Exception:
        return {"status": "error", "checks": {"db": "error"}}, 503


@router.get("/version")
async def version():
    return {"version": settings.app_version}
