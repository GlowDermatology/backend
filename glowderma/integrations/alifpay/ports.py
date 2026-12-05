"""The Alifpay port (docs/integrations/alifpay.md; Alifpay API v2, docs.alifpay.uz).

We create an **invoice** (``POST /invoice``: one line priced at the order total, https return and webhook
URLs, a ``timeout``) and send the payer to the hosted checkout page ``<checkout base>/?invoice=<id>``.
Alifpay posts a signed webhook, which is only a hint: our own ``getInvoice`` call is the one source of
truth. Alifpay has no way to cancel an unpaid invoice and no idempotency key on ``/invoice`` (the adapter
never resends a create that may have left), and refunds are full only (``POST /refundInvoice``, no
amount).

``registry.get_alifpay(scenario)`` picks the adapter from ``settings.ALIFPAY_MODE`` (default ``fake``,
never ``INTEGRATIONS_MODE``). Amounts at this port are **tiyin** (1 so'm = 100 tiyin): callers convert
with :func:`.protocol.to_tiyin` and compare with :func:`.protocol.matches_som`.

Errors: :class:`AlifpayUnavailable`: no usable answer, the outcome is unknown (``sent`` is false only when
the request provably never left); its subclass :class:`AlifpayNotProcessed`: Alifpay did not process the
request (nothing happened, safe to repeat); :class:`AlifpayRejected`: a definitive refusal with Alifpay's
numeric error code as text (``"1005"``), ``http_<status>`` or one of our own pre-send codes
(``amount_out_of_range``, ``invalid_url``, ``invalid_invoice_id``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

# The customer waits on create_invoice: a shorter bound than the workers' calls.
CREATE_TIMEOUT_SECONDS = 4.0
WORKER_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True, slots=True)
class Invoice:
    """A created invoice: Alifpay's ``id`` (a UUID), when it was created (``None`` when the answer has no
    readable ``created_at``) and the ``timeout`` in seconds it will accept payments for."""

    id: str
    created_at: datetime | None
    timeout: int


@dataclass(frozen=True, slots=True)
class InvoiceStatus:
    """``getInvoice`` / ``refundInvoice`` (amounts in tiyin). ``payment_status`` is ``None`` while no payment
    attempt exists; it is Alifpay's own text (see :mod:`.protocol` for the sets) and an unknown value is never
    read as paid."""

    id: str
    price: int
    payment_status: str | None = None
    payment_id: str | None = None
    payment_amount: int | None = None


class AlifpayError(Exception):
    """Base class of the typed Alifpay failures."""


class AlifpayUnavailable(AlifpayError):
    """No usable answer; the outcome of a call in flight is unknown unless ``sent`` is false."""

    def __init__(self, message: str, *, sent: bool = True) -> None:
        super().__init__(message)
        self.sent = sent


class AlifpayNotProcessed(AlifpayUnavailable):
    """Alifpay did not process the request (a redirect, 401/403/408/425/429) or it never left: repeat
    later."""

    def __init__(self, message: str) -> None:
        super().__init__(message, sent=False)


class AlifpayRejected(AlifpayError):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


class Alifpay(Protocol):
    name: str

    def is_configured(self) -> bool:
        """Settings only, nothing is sent (the readiness probe)."""
        ...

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
        """Create an invoice with one line ``title`` × 1 priced at ``amount_tiyin`` (so ``price`` is the
        order total); ``timeout`` is in seconds, every URL must be https; ``meta`` (our ids, never personal
        data) is echoed back by Alifpay and shown in its cabinet."""
        ...

    def get_invoice(self, invoice_id: str) -> InvoiceStatus:
        """``getInvoice`` of Alifpay's ``invoice_id``."""
        ...

    def refund_invoice(self, invoice_id: str) -> InvoiceStatus:
        """Refund the invoice's payment in full. The result is asynchronous: ``PENDING_REVERSAL`` until
        ``getInvoice`` shows ``REVERTED``."""
        ...
