FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8000
WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY alembic.ini ./
COPY migrations ./migrations
RUN useradd --create-home hisaab && chown hisaab /srv
USER hisaab

EXPOSE 8000
# No --forwarded-allow-ips '*': trusting X-Forwarded-For from any client let callers forge
# their IP and bypass the rate limiter. The app derives the client IP itself from
# TRUSTED_PROXY_HOPS (see app/config.py and app/audit.py).
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
