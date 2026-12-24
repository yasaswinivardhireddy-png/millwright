FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.13-slim
# The SQL Server driver needs these; everything else is a wheel.
RUN apt-get update && apt-get install -y --no-install-recommends libltdl7 libkrb5-3 libgssapi-krb5-2 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml README.md ./
COPY millwright/ millwright/
RUN pip install --no-cache-dir .
COPY sql/ sql/
COPY --from=web /web/dist web/dist
RUN useradd --system millwright
USER millwright
# Run from /app so that the SQL files and the console are found next to the package.
ENV PYTHONPATH=/app PYTHONUNBUFFERED=1
CMD ["python", "-m", "millwright", "api", "--host", "0.0.0.0"]
