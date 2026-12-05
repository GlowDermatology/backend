"""``POST webhooks/alifpay/`` (docs/integrations/alifpay.md): Alifpay's payment webhook.

**What Alifpay sends**: the invoice (``{id, price, payment: {id, amount, status}, …}``) or the payment
(``{id, invoice_id, amount, status, …}``; the docs describe both) as JSON to the ``webhook_url`` of the
invoice, with ``Signature: base64(HMAC-SHA256(secret, raw body))``; no event id. Alifpay retries for about an
hour and, if it never gets HTTP 200, **cancels the payment and returns the money**. So after a valid signature
this view always answers 200 — also for an order we no longer honour (the flow records a late capture and
refunds it) — and answers 500 only for an unexpected exception, so that Alifpay retries.

The body is only a hint:

1. refused while the fake runs under the production settings (``callbacks_refused("alifpay")``, 403);
2. a body over 16 KiB is 413;
3. ``Signature`` must verify over the **raw** bytes with ``ALIFPAY_WEBHOOK_SECRET`` before anything is parsed
   (else 401, a bounded ``rejected:`` row and the alert ``alifpay.webhook_bad_signature``); the optional
   ``ALIFPAY_ALLOWED_IPS`` must contain the caller (403);
4. ``?ref=`` must be this environment's HMAC payment reference (``payment_ref.verify``) → the order, else the
   call is acknowledged (200) and ignored;
5. the order's Alifpay payment whose invoice is the body's invoice id (without one: the order's pending,
   recently failed or recently paid Alifpay payments) is re-read: the ``WebhookInbox`` key
   ``"{order_id}:{invoice or payment id}:{payment status}"`` drops repeats, then ``alifpay.sync_invoice`` is
   enqueued — ``getInvoice``, never the body, decides (``commerce.alifpay_flow.apply_status``). No Alifpay
   call runs in the request.

The signature, the ``ref`` and any card or phone data in the body never reach a log or a stored row (the
stored payload keeps the allow-listed fields only; ``WebhookInbox.path`` has no query string).
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from typing import Any

from django.conf import settings
from django.db import transaction
from rest_framework.request import Request
from rest_framework.response import Response

from glowderma.accounts.api.customer_base import WebhookAPIView
from glowderma.commerce import alifpay_flow, payment_ref
from glowderma.commerce.api.webhooks import inbox
from glowderma.commerce.api.webhooks.schemas.alifpay import ALIFPAY_WEBHOOK_POST
from glowderma.core import alerts, enums, integration_modes, timeutils
from glowderma.integrations.alifpay import protocol
from glowderma.payments import selectors as payment_selectors

logger = logging.getLogger(__name__)
PROVIDER = "alifpay"
OK: dict[str, Any] = {"ok": True}
IGNORED: dict[str, Any] = {"ok": True, "ignored": True}
REFUSED: dict[str, Any] = {"ok": False}
MAX_BODY_BYTES = 16 * 1024


def _body(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError, RecursionError:
        return None


def _candidates(order_id: int, invoice_id: str, now: datetime) -> list[payment_selectors.PaymentRow]:
    """The order's Alifpay payments the webhook may be about: the one holding ``invoice_id``; without an
    invoice id the pending ones, those failed within the late window and those paid within the reversal
    one."""
    rows = [
        row
        for row in payment_selectors.payments_of_order(order_id)
        if row.provider == enums.PaymentProvider.ALIFPAY and row.transaction_id
    ]
    if invoice_id:
        return [row for row in rows if (row.transaction_id or "").lower() == invoice_id]
    found: list[payment_selectors.PaymentRow] = []
    for row in rows:
        if row.status == enums.PaymentStatus.PENDING:
            found.append(row)
        elif (
            row.status == enums.PaymentStatus.FAILED
            and row.failed_at is not None
            and row.failed_at >= now - alifpay_flow.LATE_WINDOW
        ):
            found.append(row)
        elif (
            row.status == enums.PaymentStatus.PAID
            and row.confirmed_at is not None
            and row.confirmed_at >= now - alifpay_flow.REVERSAL_WINDOW
        ):
            found.append(row)
    return found


class AlifpayWebhookView(WebhookAPIView):
    @ALIFPAY_WEBHOOK_POST
    def post(self, request: Request) -> Response:
        started = time.monotonic()
        try:
            return self._handle(request, started)
        except Exception:
            logger.exception("alifpay.webhook failed; everything rolled back")
            return Response(REFUSED, status=500)  # Alifpay retries: a 200 here could lose a payment

    def _handle(self, request: Request, started: float) -> Response:
        if integration_modes.callbacks_refused(PROVIDER):
            inbox.store_rejected(
                PROVIDER, request, None, status=403, body=REFUSED, error_code="fake_mode", started=started
            )
            return Response(REFUSED, status=403)
        length = str(request.META.get("CONTENT_LENGTH") or "0")
        raw = request.body
        if (length.isdigit() and int(length) > MAX_BODY_BYTES) or len(raw) > MAX_BODY_BYTES:
            # the header is the caller's: only an integer reaches the log line
            logger.warning("alifpay.webhook_too_large %s", {"bytes": int(length) if length.isdigit() else -1})
            return Response(REFUSED, status=413)
        secret = str(getattr(settings, "ALIFPAY_WEBHOOK_SECRET", "") or "")
        if not protocol.verify(secret, raw, request.headers.get(protocol.SIGNATURE_HEADER)):
            row = inbox.store_rejected(
                PROVIDER, request, None, status=401, body=REFUSED, error_code="bad_signature", started=started
            )
            details = {"inbox_id": row.pk if row is not None else 0}
            logger.warning("alifpay.webhook_bad_signature %s", details)
            transaction.on_commit(
                lambda: alerts.alert("alifpay.webhook_bad_signature", details, scope=PROVIDER), robust=True
            )
            return Response(REFUSED, status=401)
        if not inbox.ip_allowed(request, getattr(settings, "ALIFPAY_ALLOWED_IPS", [])):
            inbox.store_rejected(
                PROVIDER, request, None, status=403, body=REFUSED, error_code="ip_refused", started=started
            )
            return Response(REFUSED, status=403)
        payload = protocol.webhook_fields(_body(raw))  # allow-listed fields only: the hint, and all we store
        order_id = payment_ref.verify(request.query_params.get("ref"))
        if order_id is None:
            logger.warning("alifpay.webhook_foreign_order")
            inbox.store_rejected(
                PROVIDER,
                request,
                payload,
                status=200,
                body=IGNORED,
                error_code="foreign_order",
                started=started,
            )
            return Response(IGNORED)
        invoice_id = payload.get("invoice_id", "").lower()
        matched = _candidates(order_id, invoice_id, timeutils.now())
        if not matched:
            logger.warning("alifpay.webhook_unknown_invoice %s", {"order_id": order_id})
            inbox.store_rejected(
                PROVIDER,
                request,
                payload,
                status=200,
                body=IGNORED,
                error_code="unknown_invoice",
                started=started,
            )
            return Response(IGNORED)
        subject = invoice_id or payload.get("payment_id", "")
        event_key = f"{order_id}:{subject}:{payload.get('payment_status', '')}"
        with transaction.atomic():
            duplicate = inbox.exists(PROVIDER, event_key) is not None
            if not duplicate:
                for candidate in matched:
                    alifpay_flow.enqueue_sync(candidate.id, event_key)
            inbox.store_delivery(
                PROVIDER,
                event_key,
                request,
                payload,
                status=200,
                body=OK,
                outcome=inbox.OUTCOME_DUPLICATE if duplicate else inbox.OUTCOME_ACCEPTED,
                entity_ref=f"order:{order_id}",
                started=started,
            )
        return Response(OK)
