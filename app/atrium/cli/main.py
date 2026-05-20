import typer
import asyncio
import subprocess
import shutil
import secrets
from datetime import datetime, timezone

app = typer.Typer()


@app.command()
def serve():
    """Start the FastAPI server."""
    import uvicorn
    from atrium.config import settings
    uvicorn.run("atrium.main:app", host=settings.host, port=settings.port,
                log_level=settings.log_level.lower(), proxy_headers=settings.behind_proxy)


@app.command()
def migrate():
    """Run database migrations."""
    from alembic.config import Config
    from alembic import command
    alembic_cfg = Config("alembic.ini")
    command.upgrade(alembic_cfg, "head")
    typer.echo("Migrations complete.")


@app.command()
def worker():
    """Run outbox worker as standalone process."""
    from atrium.outbox.worker import OutboxWorker
    from atrium.events.handlers import register_handlers
    w = OutboxWorker()
    register_handlers(w)
    loop = asyncio.get_event_loop()
    loop.run_until_complete(w.start())
    try:
        loop.run_forever()
    except KeyboardInterrupt:
        loop.run_until_complete(w.stop())


@app.command()
def user_list():
    """List all users."""
    async def _run():
        from atrium.db.session import async_session_factory
        from atrium.db.models import UserModel
        from sqlalchemy import select
        async with async_session_factory() as session:
            result = await session.execute(select(UserModel))
            for u in result.scalars():
                typer.echo(f"{u.id}\t{u.email}\t{u.role}\t{u.is_active}\t{u.created_at}")
    asyncio.run(_run())


@app.command()
def user_promote(email: str):
    """Promote user to admin by email."""
    async def _run():
        from atrium.db.session import async_session_factory
        from atrium.db.models import UserModel
        from sqlalchemy import select
        async with async_session_factory() as session:
            result = await session.execute(select(UserModel).where(UserModel.email == email))
            user = result.scalar_one_or_none()
            if not user:
                typer.echo(f"User {email} not found.", err=True)
                raise typer.Exit(1)
            user.role = "admin"
            await session.flush()
            typer.echo(f"Promoted {email} to admin.")
    asyncio.run(_run())


@app.command()
def user_deactivate(email: str):
    """Deactivate a user."""
    async def _run():
        from atrium.db.session import async_session_factory
        from atrium.db.models import UserModel
        from sqlalchemy import select
        async with async_session_factory() as session:
            result = await session.execute(select(UserModel).where(UserModel.email == email))
            user = result.scalar_one_or_none()
            if not user:
                typer.echo(f"User {email} not found.", err=True)
                raise typer.Exit(1)
            user.is_active = False
            await session.flush()
            typer.echo(f"Deactivated {email}.")
    asyncio.run(_run())


@app.command()
def chat_purge(before: str = typer.Option(..., "--before", help="ISO datetime, e.g. 2025-01-01T00:00:00Z")):
    """Archive chats last updated before given date."""
    async def _run():
        from atrium.db.session import async_session_factory
        from atrium.db.models import ChatModel
        from sqlalchemy import select
        cutoff = datetime.fromisoformat(before).replace(tzinfo=timezone.utc)
        async with async_session_factory() as session:
            result = await session.execute(
                select(ChatModel).where(ChatModel.updated_at < cutoff, ChatModel.archived_at.is_(None)))
            count = 0
            for chat in result.scalars():
                chat.archived_at = datetime.now(timezone.utc)
                count += 1
            await session.flush()
            typer.echo(f"Archived {count} chats.")
    asyncio.run(_run())


@app.command()
def config_check():
    """Validate current configuration."""
    from atrium.config import settings
    errors = []
    if not settings.jwt_secret_ok:
        errors.append("ATRIUM_JWT_SECRET must be >= 32 characters")
    if not settings.csrf_secret_ok:
        errors.append("ATRIUM_CSRF_SECRET must be >= 32 characters")
    oauth_configured = (bool(settings.google_client_id and settings.google_client_secret) or
                        bool(settings.github_client_id and settings.github_client_secret))
    if not oauth_configured:
        errors.append("At least one OAuth provider (Google or GitHub) must be configured")
    if settings.llm_provider == "deepseek" and not settings.deepseek_api_key:
        errors.append("ATRIUM_DEEPSEEK_API_KEY is required when llm_provider=deepseek")
    for err in errors:
        typer.echo(f"ERROR: {err}", err=True)
    if errors:
        typer.echo(f"\n{len(errors)} error(s) found.", err=True)
        raise typer.Exit(1)
    typer.echo("Configuration valid.")


@app.command()
def secrets_generate():
    """Generate secure JWT and CSRF secrets."""
    typer.echo(f"ATRIUM_JWT_SECRET={secrets.token_urlsafe(32)}")
    typer.echo(f"ATRIUM_CSRF_SECRET={secrets.token_urlsafe(32)}")


@app.command()
def backup(output: str = typer.Option("./backup.sql", "--output")):
    """Backup database."""
    from atrium.config import settings
    if settings.db_driver == "sqlite":
        shutil.copy2(settings.db_sqlite_path, output)
        typer.echo(f"SQLite backup saved to {output}")
    else:
        subprocess.run(f"pg_dump {settings.effective_db_url} > {output}", shell=True, check=True)
        typer.echo(f"PostgreSQL backup saved to {output}")


@app.command()
def restore(input: str = typer.Option(..., "--input")):
    """Restore database from backup."""
    from atrium.config import settings
    if settings.db_driver == "sqlite":
        shutil.copy2(input, settings.db_sqlite_path)
        typer.echo(f"SQLite restored from {input}")
    else:
        subprocess.run(f"psql {settings.effective_db_url} < {input}", shell=True, check=True)
        typer.echo(f"PostgreSQL restored from {input}")


if __name__ == "__main__":
    app()
