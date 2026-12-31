FROM node:22-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
ENV VITE_API_BASE_URL="" VITE_DEPLOY_ENV=staging
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 FRONTEND_DIST=/app/frontend-dist
WORKDIR /app/backend
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ /app/backend/
COPY db/ /app/db/
COPY --from=frontend /frontend/dist/ /app/frontend-dist/
RUN useradd --create-home zionhilt && chown -R zionhilt:zionhilt /app
USER zionhilt
EXPOSE 10000
CMD ["python", "-m", "scripts.staging", "web"]
