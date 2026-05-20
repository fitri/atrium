FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml .
RUN pip install --no-cache-dir .

COPY alembic.ini .
COPY alembic/ alembic/
COPY atrium/ atrium/

RUN mkdir -p /app/data

EXPOSE 8000
CMD ["atrium", "serve"]
