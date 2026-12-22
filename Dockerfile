FROM node:22-slim AS web
WORKDIR /web
COPY web/package*.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml ./
COPY ledgercrew ledgercrew
RUN pip install --no-cache-dir -e .
COPY samples samples
COPY evals/results evals/results
COPY --from=web /web/dist web/dist
RUN useradd --create-home crew
USER crew
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn ledgercrew.api:app --host 0.0.0.0 --port ${PORT:-8000}"]
