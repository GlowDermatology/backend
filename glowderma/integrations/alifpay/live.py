"""Live Alifpay adapter (``ALIFPAY_MODE=live``; docs/integrations/alifpay.md).

Every call is ``POST {ALIFPAY_API_BASE_URL}/<method>`` with a JSON body and the ``Token`` header. Alifpay
reports failures **with HTTP 200** and a body ``{"error": {"code", "message"}}``, so the body is read
before an answer is trusted. Failure mapping:

* the request provably never left, or Alifpay says it did not process it (a redirect, never followed;
  401/403/408/425/429) -> :class:`AlifpayNotProcessed`;
* no usable answer after the request may have left (timeout, broken body), HTTP 5xx, an error envelope
  whose code is 1003 (internal) or 1004 (not found: retry, the invoice may not be visible yet) or has no
  readable code, or a success body the adapter cannot read -> :class:`AlifpayUnavailable` (outcome
  unknown);
* any other error envelope (1001, 1002, 1005, 1007, 1105, an unknown code) or another 4xx ->
  :class:`AlifpayRejected` (``str(code)`` / ``http_<status>``, Alifpay's message with digit runs masked).

Nothing is ever resent after the request may have left (``POST /invoice`` has no idempotency key).
Nothing secret is logged: not the token, not a body (``httpclient`` logs the path and the status only).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import httpx
from django.conf import settings

from .. import httpclient
from . import protocol
from .ports import (
    CREATE_TIMEOUT_SECONDS,
    WORKER_TIMEOUT_SECONDS,
    AlifpayNotProcessed,
    AlifpayRejected,
    AlifpayUnavailable,
    Invoice,
    InvoiceStatus,
)

logger = logging.getLogger(__name__)
PROVIDER = "alifpay"


class LiveAlifpay:
    name = "alifpay"

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.transport = transport

    @classmethod
    def from_settings(cls) -> LiveAlifpay:
        return cls(base_url=str(settings.ALIFPAY_API_BASE_URL), token=str(settings.ALIFPAY_TOKEN))

    def is_configured(self) -> bool:
        return bool(self.base_url.startswith("https://") and self.token.strip())

    # --- helpers --------------------------------------------------------------------------------------------

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "Content-Type": "application/json",
            protocol.TOKEN_HEADER: self.token,
        }

    def _post(self, path: str, body: dict[str, Any], *, what: str, seconds: float) -> dict[str, Any]:
        """The JSON object of an answer without an error envelope (see the module docstring for every other
        outcome)."""
        deadline = httpclient.Deadline(seconds)
        try:
            with httpclient.new_client(self.transport) as http:
                answer = httpclient.send(
                    http,
                    "POST",
                    f"{self.base_url}{path}",
                    provider=PROVIDER,
                    deadline=deadline,
                    json=body,
                    headers=self._headers(),
                )
        except httpclient.TransportFailure as exc:
            if not exc.sent:
                raise AlifpayNotProcessed(f"{what}: {exc}") from exc
            raise AlifpayUnavailable(f"{what}: {exc}") from exc
        if answer.status in (401, 403):
            logger.error("alifpay.auth_failed status=%s (check ALIFPAY_TOKEN)", answer.status)
        if answer.not_processed:
            raise AlifpayNotProcessed(f"{what}: HTTP {answer.status} (not processed)")
        if answer.status >= 500:
            raise AlifpayUnavailable(f"{what}: HTTP {answer.status}")
        data = answer.json_object()
        envelope = protocol.error_envelope(data)
        if envelope is not None:  # HTTP 200 does not mean success: the envelope is read first
            code, message = envelope
            if code is None or code in protocol.RETRYABLE_CODES:
                raise AlifpayUnavailable(
                    f"{what}: Alifpay error {code if code is not None else 'without a code'}"
                )
            if code == protocol.ERR_UNAUTHORIZED:
                logger.error("alifpay.auth_failed code=1002 (check ALIFPAY_TOKEN)")
            raise AlifpayRejected(str(code), message)
        if not answer.ok:
            raise AlifpayRejected(f"http_{answer.status}")
        return data

    # --- port -----------------------------------------------------------------------------------------------

    def create_invoice(
        self,
        *,
        amount_tiyin: int,
        title: str,
        redirect_url: str,
        cancel_url: str,
        webhook_url: str,
        timeout: int,
        meta: Mapping[str, Any] | None = None,
    ) -> Invoice:
        if not protocol.amount_in_range(amount_tiyin):
            raise AlifpayRejected("amount_out_of_range", "amount outside what Alifpay accepts per charge")
        if not all(protocol.https_url(url) for url in (redirect_url, cancel_url, webhook_url)):
            raise AlifpayRejected("invalid_url", "Alifpay accepts https URLs only")
        if not title.strip() or timeout <= 0:
            raise AlifpayRejected("invalid_request", "an invoice needs a title and a positive timeout")
        body = {
            "items": [{"name": title.strip(), "amount": 1, "price": amount_tiyin}],
            "redirect_url": redirect_url,
            "cancel_url": cancel_url,
            "webhook_url": webhook_url,
            "timeout": timeout,
            "receipt": False,
            "meta": dict(meta) if meta else {},
        }
        data = self._post(protocol.PATH_INVOICE, body, what="Alifpay invoice", seconds=CREATE_TIMEOUT_SECONDS)
        invoice = protocol.parse_invoice(data)
        if invoice is None:
            raise AlifpayUnavailable("Alifpay invoice: answer without an invoice id")
        return invoice

    def get_invoice(self, invoice_id: str) -> InvoiceStatus:
        return self._status(protocol.PATH_GET_INVOICE, invoice_id, what="Alifpay getInvoice")

    def refund_invoice(self, invoice_id: str) -> InvoiceStatus:
        return self._status(protocol.PATH_REFUND_INVOICE, invoice_id, what="Alifpay refundInvoice")

    def _status(self, path: str, invoice_id: str, *, what: str) -> InvoiceStatus:
        if not protocol.is_uuid(invoice_id):
            raise AlifpayRejected("invalid_invoice_id", "not an Alifpay invoice id")
        data = self._post(path, {"id": invoice_id}, what=what, seconds=WORKER_TIMEOUT_SECONDS)
        status = protocol.parse_invoice_status(data)
        if status is None:
            raise AlifpayUnavailable(f"{what}: answer we cannot read")
        if status.id != invoice_id.lower():
            raise AlifpayUnavailable(f"{what}: answer for another invoice")
        return status
