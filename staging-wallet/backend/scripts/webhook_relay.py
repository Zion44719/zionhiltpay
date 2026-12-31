"""Test-only tunnel origin: expose just the signed webhook, never the full API.

Run from backend: uvicorn scripts.webhook_relay:app --host 127.0.0.1 --port 8765
Then point a temporary HTTPS tunnel at http://127.0.0.1:8765.
"""
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import Response

from app.core.config import settings

WEBHOOK_PATH = "/api/payments/webhooks/paystack"
MAX_BODY = 1024 * 1024


@asynccontextmanager
async def lifespan(app):
    settings.validate_payments()
    if settings.APP_ENV != "development" or settings.PAYMENT_PROVIDER != "paystack" or settings.PAYSTACK_MODE != "test":
        raise ValueError("The temporary webhook relay requires development Paystack test mode")
    if not settings.PAYSTACK_WEBHOOK_SECRET.get_secret_value().startswith("whsec_"):
        raise ValueError("Configure the test webhook signing secret before exposing the relay")
    async with httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=False) as client:
        app.state.upstream = client
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)


@app.post(WEBHOOK_PATH)
async def relay(request: Request):
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY:
            return Response(status_code=413)
        chunks.append(chunk)
    headers = {key: request.headers[key] for key in
               ("content-type", "paystack-signature", "x-paystack-signature") if key in request.headers}
    try:
        result = await request.app.state.upstream.post("http://127.0.0.1:8000" + WEBHOOK_PATH,
                                                     content=b"".join(chunks), headers=headers)
    except httpx.HTTPError:
        return Response(status_code=503)
    return Response(content=result.content, status_code=result.status_code, media_type="application/json")
