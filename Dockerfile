FROM node:24-alpine AS portal
WORKDIR /portal
COPY apps/dealer-web/package.json apps/dealer-web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/dealer-web ./
RUN npm run test && npm run build

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src:/app

WORKDIR /app
COPY pyproject.toml README.md ./
# Só as dependências: o código entra depois, via PYTHONPATH, e mudar o código não as reinstala.
RUN mkdir -p src/flowguard && touch src/flowguard/__init__.py \
    && pip install --no-cache-dir ".[otel]" && pip uninstall -y sap-flowguard
COPY src ./src
COPY migrations ./migrations
COPY mock_sap ./mock_sap
COPY apps ./apps
COPY docs/runbooks ./docs/runbooks
COPY docs/evidence ./docs/evidence
COPY --from=portal /portal/dist ./apps/dealer-web/dist

RUN useradd --system --uid 10001 flowguard
USER 10001

EXPOSE 8000
CMD ["uvicorn", "apps.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
