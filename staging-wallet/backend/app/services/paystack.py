"""Paystack HTTP adapter. No ledger writes, implicit retries, or secret logging.

Contract references: paystack.com/docs/api/{transaction,transfer,settlement}/
and paystack.com/docs/payments/webhooks/ (checked 2026-12-30).
"""
import hashlib
import hmac
import json
import re
import time
from urllib.parse import quote, urlsplit

import httpx

from app.core.config import settings


class ProviderError(Exception):
    pass


class ProviderNotFound(ProviderError):
    pass


class ProviderPayoutBlocked(ProviderError):
    """Explicit rejection of this submission, not evidence about prior attempts."""


class PaystackGateway:
    BASE_URL = "https://api.paystack.co"

    def __init__(self, client=None):
        self.client = client

    async def request(self, method, path, *, params=None, data=None, allow_not_found=False):
        secret = settings.PAYSTACK_SECRET_KEY.get_secret_value()
        if not settings.paystack_key_matches_mode():
            raise ProviderError("provider_not_configured")
        headers = {"Authorization": f"Bearer {secret}"}
        try:
            if self.client is not None:
                response = await self.client.request(method, self.BASE_URL + path, params=params, json=data, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=settings.PAYMENT_HTTP_TIMEOUT_SECONDS, follow_redirects=False) as client:
                    response = await client.request(method, self.BASE_URL + path, params=params, json=data, headers=headers)
            payload = response.json()
        except (httpx.HTTPError, ValueError):
            raise ProviderError("provider_unavailable") from None
        if not isinstance(payload, dict):
            raise ProviderError("invalid_provider_response")
        if response.status_code >= 400 or payload.get("status") is not True:
            # Match only explicit missing-reference responses, never generic
            # errors/auth failures. An ambiguous failure must keep funds held.
            message = payload.get("message")
            message = message.strip().removesuffix(".") if isinstance(message, str) else None
            missing = response.status_code in (400, 404) and message in (
                "Transaction reference not found", "Transaction not found", "Transfer reference not found", "Transfer not found"
            )
            if allow_not_found and missing:
                raise ProviderNotFound("reference_not_found")
            if (method == "POST" and path == "/transfer" and response.status_code == 400 and
                    payload.get("status") is False and
                    message == "You cannot initiate third party payouts as a starter business"):
                raise ProviderPayoutBlocked("provider_payouts_not_enabled")
            raise ProviderError(f"provider_http_{response.status_code}")
        if "data" not in payload:
            raise ProviderError("invalid_provider_response")
        return payload

    async def verify(self, operation, reference):
        path = "/transaction/verify/" if operation == "deposit" else "/transfer/verify/"
        data = (await self.request("GET", path + quote(reference, safe=""), allow_not_found=True))["data"]
        if operation == "withdraw" and isinstance(data, dict) and data.get("recipient") and not isinstance(data["recipient"], dict):
            data["recipient"] = (await self.request("GET", "/transferrecipient/" + quote(str(data["recipient"]), safe="")))["data"]
        return data

    async def initialize(self, payment, email):
        separator = "&" if "?" in settings.PAYSTACK_CALLBACK_URL else "?"
        data = (await self.request("POST", "/transaction/initialize", data={
            "amount": payment.amount_minor, "currency": payment.currency, "email": email,
            "reference": payment.provider_reference,
            "callback_url": settings.PAYSTACK_CALLBACK_URL + separator + "payment_id=" + str(payment.id),
            "metadata": json.dumps({"payment_id": str(payment.id)}),
        }))["data"]
        url = urlsplit(data.get("authorization_url", ""))
        if (data.get("reference") != payment.provider_reference or url.scheme != "https" or
                url.hostname != "checkout.paystack.com" or url.username or url.port not in (None, 443)):
            raise ProviderError("invalid_checkout_response")
        return data["authorization_url"]

    async def submit_transfer(self, payment, recipient_code):
        return (await self.request("POST", "/transfer", data={
            "source": "balance", "amount": payment.amount_minor, "currency": payment.currency,
            "reference": payment.provider_reference, "recipient": recipient_code,
            "reason": "ZionhiltPay withdrawal",
        }))["data"]

    async def create_recipient(self, account_number, bank_code):
        resolved = (await self.request("GET", "/bank/resolve", params={
            "account_number": account_number, "bank_code": bank_code,
        }))["data"]
        if resolved.get("account_number") != account_number or not resolved.get("account_name"):
            raise ProviderError("beneficiary_not_verified")
        recipient = (await self.request("POST", "/transferrecipient", data={
            "type": "nuban", "name": resolved["account_name"], "account_number": account_number,
            "bank_code": bank_code, "currency": "NGN",
        }))["data"]
        details = recipient.get("details") or {}
        if (recipient.get("domain") != settings.PAYSTACK_MODE or recipient.get("currency") != "NGN" or recipient.get("type") != "nuban" or
                recipient.get("active") is not True or not recipient.get("recipient_code") or
                details.get("account_number") != account_number or details.get("bank_code") != bank_code):
            raise ProviderError("beneficiary_mismatch")
        return recipient["recipient_code"], resolved["account_name"]

    async def pages(self, path, *, params=None):
        result, page = [], 1
        while page <= 10000:
            payload = await self.request("GET", path, params={**(params or {}), "perPage": 100, "page": page})
            items, meta = payload["data"], payload.get("meta", {})
            if (not isinstance(items, list) or type(meta.get("pageCount")) is not int or meta["pageCount"] < 0 or
                    type(meta.get("total")) is not int or meta["total"] < 0):
                raise ProviderError("incomplete_pagination")
            result.extend(items)
            if page >= meta["pageCount"]:
                if isinstance(meta.get("total"), int) and len(result) != meta["total"]:
                    raise ProviderError("incomplete_pagination")
                return result
            if not items:
                raise ProviderError("incomplete_pagination")
            page += 1
        raise ProviderError("pagination_limit")

    async def settlements(self, start, end):
        return await self.pages("/settlement", params={"from": start.isoformat(), "to": end.isoformat(), "subaccount": "none"})

    async def settlement_items(self, settlement_id):
        return await self.pages(f"/settlement/{quote(str(settlement_id), safe='')}/transactions")

    async def banks(self):
        result, cursor, seen = [], None, set()
        for _ in range(100):
            params = {"country": "nigeria", "currency": "NGN", "perPage": 100, "use_cursor": "true"}
            if cursor: params["next"] = cursor
            payload = await self.request("GET", "/bank", params=params)
            if not isinstance(payload["data"], list): raise ProviderError("invalid_bank_list")
            result.extend({"name": b["name"], "code": b["code"]} for b in payload["data"]
                          if b.get("active") and b.get("type") == "nuban")
            cursor = (payload.get("meta") or {}).get("next")
            if not cursor: return result
            if cursor in seen: raise ProviderError("incomplete_pagination")
            seen.add(cursor)
        raise ProviderError("pagination_limit")


def verify_webhook(raw, headers, *, now=None):
    """New timestamped scheme, or legacy only when no whsec is configured."""
    signing = settings.PAYSTACK_WEBHOOK_SECRET.get_secret_value()
    if signing:
        parts = [part.strip().split("=", 1) for part in headers.get("paystack-signature", "").split(",")]
        parts = [part for part in parts if len(part) == 2]
        timestamps = [value for key, value in parts if key == "t"]
        if len(timestamps) != 1 or not re.fullmatch(r"[0-9]{1,12}", timestamps[0]): return False
        timestamp = timestamps[0]
        if abs((time.time() if now is None else now) - int(timestamp)) > 300: return False
        expected = hmac.new(signing.encode(), timestamp.encode() + b"." + raw, hashlib.sha512).hexdigest()
        return any(key == "v1" and ":" in value and re.fullmatch(r"[0-9a-f]{128}", value.split(":", 1)[1]) and
                   hmac.compare_digest(expected, value.split(":", 1)[1])
                   for key, value in parts)
    secret = settings.PAYSTACK_SECRET_KEY.get_secret_value()
    # Restricted keys never sign legacy webhooks. Polling still works without
    # whsec; webhooks stay disabled until a signing secret is configured.
    if not secret.startswith(f"sk_{settings.PAYSTACK_MODE}_"): return False
    expected = hmac.new(secret.encode(), raw, hashlib.sha512).hexdigest()
    signature = headers.get("x-paystack-signature", "")
    return bool(re.fullmatch(r"[0-9a-f]{128}", signature)) and hmac.compare_digest(expected, signature)


paystack = PaystackGateway()
