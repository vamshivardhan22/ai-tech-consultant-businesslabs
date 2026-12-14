FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml .
RUN pip install --no-cache-dir fastapi uvicorn[standard] httpx beautifulsoup4 pydantic pydantic-settings anthropic numpy aiosqlite structlog python-dotenv
COPY app ./app
COPY scripts ./scripts
EXPOSE 8001
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8001}"]
