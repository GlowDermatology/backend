"""Deterministic Alifpay for tests, the demo seed and local end-to-end runs (``ALIFPAY_MODE=fake``).

The fake keeps its "Alifpay database" (created invoices and their payment) in the Django cache
(``alifpay:fake:invoice:<id>``), so the web process that creates an invoice and the worker that asks for
its status see the same invoice under the local settings (Redis). Scenario switches
(``Order.metadata["fake"]["alifpay"]``):

* ``create``: ``"down"`` -> :class:`AlifpayNotProcessed`; ``"unknown"`` -> the invoice is created but
  :class:`AlifpayUnavailable` is raised (the answer was lost); ``"rejected"`` -> ``AlifpayRejected("1005")``;
* ``status``: ``"down"`` -> :class:`AlifpayUnavailable`; a payment status (``"SUCCEEDED"``, ``"DECLINED"``,
  ...) -> reported regardless of what happened (``SUCCEEDED`` with the full amount);
* ``refund``: absent / ``"succeeded"`` -> the payment is ``REVERTED`` at once; ``"pending"`` ->
  ``PENDING_REVERSAL`` until :func:`finish_refund`; ``"rejected"`` -> ``AlifpayRejected("1007")``;
  ``"unknown"`` -> applied, then :class:`AlifpayUnavailable`; ``"down"`` -> :class:`AlifpayNotProcessed`.

:func:`pay` / :func:`fail` / :func:`expire` play the payer on the hosted checkout (tests,
``dev/.../simulate/``). A failed attempt leaves the invoice payable (as Alifpay does), so :func:`pay`
after :func:`fail` succeeds; an expired invoice takes no payment. Under the local/test settings every call
is recorded in :data:`calls`; under the production settings nothing is.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from django.core.cache import cache

from glowderma.core import integration_modes, timeutils

from . import protocol
from .ports import (
    AlifpayNotProcessed,
    AlifpayRejected,
    AlifpayUnavailable,
    Invoice,
    InvoiceStatus,
)

KEY = "alifpay:fake:invoice:{}"
TTL_SECONDS = 7 * 24 * 3600
calls: list[tuple[str, str]] = []
_keys: set[str] = set()


def reset() -> None:
    """Forget every fake invoice and recorded call (tests)."""
    cache.delete_many(list(_keys))
    _keys.clear()
    calls.clear()


def _record(method: str, ref: str) -> None:
    if integration_modes.dev_features_allowed():
        calls.append((method, ref))


def _load(invoice_id: str) -> dict[str, Any] | None:
    value = cache.get(KEY.format(invoice_id))
    return value if isinstance(value, dict) else None


def _save(invoice: dict[str, Any]) -> None:
    key = KEY.format(invoice["id"])
    _keys.add(key)
    cache.set(key, invoice, timeout=TTL_SECONDS)


def _payment(invoice: dict[str, Any], status: str) -> None:
    payment = invoice["payment"]
    if payment is None:
        invoice["payment"] = {"id": str(uuid.uuid4()), "amount": invoice["price"], "status": status}
    else:
        payment["status"] = status


def pay(invoice_id: str) -> None:
    """The payer paid on the checkout page: ``SUCCEEDED`` with the full price (a no-op for an unknown, expired
    or already paid invoice)."""
    invoice = _load(invoice_id)
    if invoice is None or invoice["expired"] or _settled(invoice):
        return
    _payment(invoice, protocol.SUCCEEDED)
    _save(invoice)


def fail(invoice_id: str, status: str = protocol.DECLINED) -> None:
    """One attempt failed (``status`` is a failure status): the invoice stays payable."""
    if status not in protocol.FAILED_STATUSES:
        raise ValueError(f"{status!r} is not a failed payment status")
    invoice = _load(invoice_id)
    if invoice is None or invoice["expired"] or _settled(invoice):
        return
    _payment(invoice, status)
    _save(invoice)


def expire(invoice_id: str) -> None:
    """The invoice's timeout ran out: it takes no more payments (a payment it already has is kept)."""
    invoice = _load(invoice_id)
    if invoice is None:
        return
    invoice["expired"] = True
    _save(invoice)


def finish_refund(invoice_id: str) -> None:
    """End a ``"pending"`` refund: ``PENDING_REVERSAL`` → ``REVERTED``."""
    invoice = _load(invoice_id)
    if invoice is None or invoice["payment"] is None:
        return
    if invoice["payment"]["status"] == protocol.PENDING_REVERSAL:
        invoice["payment"]["status"] = protocol.REVERTED
        _save(invoice)


def _settled(invoice: dict[str, Any]) -> bool:
    """A payment that took money (or is giving it back): the invoice is not payable again."""
    payment = invoice["payment"]
    return payment is not None and (
        payment["status"] == protocol.SUCCEEDED or payment["status"] in protocol.REVERSAL_STATUSES
    )


def _status(invoice: dict[str, Any], forced: object) -> InvoiceStatus:
    payment = invoice["payment"]
    if isinstance(forced, str) and forced in protocol.PAYMENT_STATUSES:
        payment = {
            "id": payment["id"] if payment else str(uuid.uuid4()),
            "amount": invoice["price"],
            "status": forced,
        }
    if payment is None:
        return InvoiceStatus(id=invoice["id"], price=int(invoice["price"]))
    return InvoiceStatus(
        id=invoice["id"],
        price=int(invoice["price"]),
        payment_status=str(payment["status"]),
        payment_id=str(payment["id"]),
        payment_amount=int(payment["amount"]),
    )


class FakeAlifpay:
    name = "alifpay"

    def __init__(self, scenario: Mapping[str, Any] | None = None) -> None:
        self.scenario: Mapping[str, Any] = scenario or {}

    def is_configured(self) -> bool:
        return True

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
        _record("create_invoice", title)
        outcome = self.scenario.get("create")
        if outcome == "down":
            raise AlifpayNotProcessed("Alifpay did not answer (fake: down)")
        if outcome == "rejected":
            raise AlifpayRejected(str(protocol.ERR_INVALID_PARAMS), "Invalid parameters (fake)")
        if not protocol.amount_in_range(amount_tiyin):
            raise AlifpayRejected("amount_out_of_range", "amount outside what Alifpay accepts per charge")
        invoice_id = str(uuid.uuid4())
        created_at = timeutils.now()
        _save(
            {
                "id": invoice_id,
                "price": amount_tiyin,
                "title": title,
                "created_at": created_at.isoformat(),
                "timeout": timeout,
                "expired": False,
                "payment": None,
            }
        )
        if outcome == "unknown":
            raise AlifpayUnavailable("Alifpay did not answer after the invoice was sent (fake: unknown)")
        return Invoice(id=invoice_id, created_at=created_at, timeout=timeout)

    def get_invoice(self, invoice_id: str) -> InvoiceStatus:
        _record("get_invoice", invoice_id)
        forced = self.scenario.get("status")
        if forced == "down":
            raise AlifpayUnavailable("Alifpay did not answer (fake: status down)")
        invoice = _load(invoice_id)
        if invoice is None:
            raise AlifpayUnavailable("Invoice not found (fake: 1004)")
        return _status(invoice, forced)

    def refund_invoice(self, invoice_id: str) -> InvoiceStatus:
        _record("refund_invoice", invoice_id)
        outcome = str(self.scenario.get("refund") or "succeeded")
        if outcome == "down":
            raise AlifpayNotProcessed("Alifpay did not answer (fake: refund down)")
        if outcome == "rejected":
            raise AlifpayRejected(str(protocol.ERR_REFUSED), "Refund refused (fake)")
        invoice = _load(invoice_id)
        if invoice is None:
            raise AlifpayUnavailable("Invoice not found (fake: 1004)")
        payment = invoice["payment"]
        if payment is None or payment["status"] != protocol.SUCCEEDED:
            raise AlifpayRejected(
                str(protocol.ERR_REFUSED), "Only a succeeded payment can be refunded (fake)"
            )
        payment["status"] = protocol.PENDING_REVERSAL if outcome == "pending" else protocol.REVERTED
        _save(invoice)
        if outcome == "unknown":
            raise AlifpayUnavailable("Alifpay did not answer after the refund was sent (fake: unknown)")
        return _status(invoice, None)
