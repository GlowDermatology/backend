"""OpenAPI declarations for ``POST webhooks/alifpay/`` (docs/integrations/alifpay.md): Alifpay's payment
webhook.

Alifpay posts the invoice (or the payment) as JSON to the per-invoice ``webhook_url`` we gave it
(``https://<api>/api/v1/webhooks/alifpay/?ref=<payment reference>``) with the header ``Signature``, the base64
HMAC-SHA256 of the raw body. The signature is verified over the raw bytes before the body is read; then the
body is only a hint: our payment is found by the invoice id, ``alifpay.sync_invoice`` is enqueued
(``getInvoice`` decides) and 200 answers — Alifpay cancels and refunds a payment whose webhook never gets
HTTP 200."""

from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema

ALIFPAY_WEBHOOK_POST = extend_schema(
    operation_id="webhook_alifpay",
    description="Alifpay payment webhook (a signed hint): the `Signature` header is the base64 HMAC-SHA256 "
    "of the raw body; `?ref=` is our payment reference. Answers 200 for a verified signature (also for an "
    "order we no longer honour) and re-reads the invoice asynchronously.",
    parameters=[OpenApiParameter("ref", OpenApiTypes.STR, required=True)],
    request=OpenApiTypes.OBJECT,
    responses={
        200: OpenApiTypes.OBJECT,
        401: OpenApiTypes.OBJECT,
        403: OpenApiTypes.OBJECT,
        413: OpenApiTypes.OBJECT,
    },
    auth=[],
)


__all__ = [
    "ALIFPAY_WEBHOOK_POST",
]
