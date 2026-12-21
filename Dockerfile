FROM ghcr.io/astral-sh/uv:debian AS dependency
WORKDIR /app

RUN apt update && apt install python3-dev libpq-dev gcc -y
COPY  . .
RUN uv sync

# For development
EXPOSE 8000

# For production/staging
EXPOSE 5004
