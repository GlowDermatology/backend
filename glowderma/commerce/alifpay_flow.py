"""The Alifpay flows of an order (docs/integrations/alifpay.md): start a payment, learn its outcome,
reconcile, refund.

**Starting a payment** (:func:`prepare_invoice`, before ``PayView``'s ``@idempotent`` transaction; no row lock
is held while Alifpay answers): a payment row owns at most one Alifpay invoice. While it is alive the stored
checkout link is handed out again — Alifpay cannot cancel an unpaid invoice, so a second invoice for the same
order could be paid next to the first and a second tap never creates one. A spent invoice (its ``timeout`` and
the settle margin are over) is replaced: the row fails ``abandoned`` and a new pending row gets a new invoice
(a create whose answer was lost left an invoice nobody holds a link to; its short ``timeout`` ends it). An
invoice is only created while the reservation outlives it by enough that it ends inside
``PAYMENT_IN_FLIGHT_GRACE_SECONDS`` (else 409 ``order_expired``), for an amount Alifpay takes per charge (else
409 ``amount_out_of_range``, nothing written) and with https return URLs (else 503, nothing sent).

**Learning the outcome**: the webhook is only a hint (``webhooks/alifpay.py`` → outbox
``alifpay.sync_invoice``); :func:`sync_payment` asks ``getInvoice`` with no lock held and :func:`apply_status`
decides under the Order lock: ``SUCCEEDED`` for **our** invoice and **exactly** the amount honours the capture
(``mark_paid``) or records it as a late capture with an automatic refund (``late_capture_case``). A failed
attempt is never final while the invoice is alive (the customer may pay with another card): the payment fails
only once the invoice is over without a success. A reversal of a ``paid`` payment that we did not ask for is
alerted (Alifpay itself returns the money of a payment whose webhook never got HTTP 200).

**Reconcile** (:func:`reconcile`, beat ``commerce-reconcile-alifpay``): pending Alifpay payments with an
invoice, payments we failed within :data:`LATE_WINDOW` (a capture whose webhooks were all lost), payments paid
within :data:`REVERSAL_WINDOW` (a reversal), and Alifpay refunds still ``submitting``.

**Refunds** (:func:`submit_refund`, the ``refund.submit`` handler's Alifpay branch): full refunds only
(``refundInvoice`` has no amount and no idempotency key), so ``getInvoice`` is read **before** every send and
a
refund Alifpay already reverts (or is reverting) is never sent again; the refund stays ``submitting`` until
``getInvoice`` shows ``REVERTED``.

Logs carry ids and codes only — never a card, a phone number, a checkout URL or a payment reference.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.db import transaction

from glowderma.commerce import locks, payment_ref, selectors, services, topics
from glowderma.commerce.models import Order
from glowderma.core import alerts, enums, integration_modes, outbox, timeutils
from glowderma.core.api.exceptions import AmountOutOfRange, OrderExpired, ProviderUnavailable
from glowderma.integrations.alifpay import protocol
from glowderma.integrations.alifpay.ports import (
    AlifpayNotProcessed,
    AlifpayRejected,
    AlifpayUnavailable,
    InvoiceStatus,
)
from glowderma.integrations.alifpay.registry import get_alifpay
from glowderma.payments import selectors as payment_selectors
from glowderma.payments import services as payment_services
from glowderma.payments.models import (
    ALIFPAY_SETTLE_MARGIN,
    OPEN_REFUND_STATES,
    Payment,
    Refund,
    alifpay_invoice_over,
)

logger = logging.getLogger(__name__)

PROVIDER = enums.PaymentProvider.ALIFPAY.value
# How long after we failed an Alifpay payment the reconciler still asks Alifpay about it (a lost capture).
LATE_WINDOW = timedelta(hours=24)
# How long after a payment was paid the reconciler still asks whether Alifpay reversed it (plan A1).
REVERSAL_WINDOW = timedelta(hours=2)
# A refund Alifpay accepted but has not finished after this long is logged for staff (still polled).
REFUND_STUCK_AFTER = timedelta(hours=2)
# A refund claimed without a final answer is looked at again (and, if still unsent, sent) after the outbox
# lease.
REFUND_RESEND_AFTER = timedelta(minutes=5)
PRODUCT_NAME = "Glow Derma #{order_id}"


def _state_instant(state: dict[str, Any], key: str) -> datetime | None:
    raw = state.get(key)
    if isinstance(raw, str) and raw:
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            return None
    return None


def invoice_window_open(order: Order, now: datetime) -> bool:
    """Whether an invoice created now would end (plus the settle margin) inside the reservation's grace."""
    expires = order.reservation_expires_at
    timeout = timedelta(seconds=int(settings.ALIFPAY_INVOICE_TIMEOUT_SECS))
    grace = timedelta(seconds=int(settings.PAYMENT_IN_FLIGHT_GRACE_SECONDS))
    return expires is not None and now + timeout + ALIFPAY_SETTLE_MARGIN <= expires + grace


def stored_link(payment: payment_selectors.PaymentRow, now: datetime) -> str | None:
    """The payment's checkout link while its invoice takes payments (before its timeout ends), else
    ``None``. Between the timeout and the settle margin no link is handed out and none is replaced either."""
    state = payment.provider_state if isinstance(payment.provider_state, dict) else {}
    url = state.get("checkout_url")
    if payment.provider != PROVIDER or payment.status != enums.PaymentStatus.PENDING:
        return None
    ends = _state_instant(state, "invoice_expires_at")
    if not payment.transaction_id or ends is None or now >= ends or not isinstance(url, str) or not url:
        return None
    return url


def webhook_url(order_id: int) -> str:
    """The per-invoice webhook URL: ``?ref=`` is our HMAC payment reference (it also stops another
    environment's calls). Never logged."""
    base = str(settings.ALIFPAY_WEBHOOK_BASE_URL).rstrip("/")
    return f"{base}/api/v1/webhooks/alifpay/?ref={payment_ref.build(order_id)}"


def prepare_invoice(order_id: int, *, return_url: str) -> None:
    """Create the order's Alifpay invoice if it needs one — ``PayView.post`` runs it **before** its
    ``@idempotent`` transaction, holding no row lock while Alifpay answers (AGENTS.md: plan under the Order
    lock and commit, call the provider holding only the advisory lock ``alifpay:pay:{order_id}``, re-lock and
    record). An order the pay handler will refuse is left alone (the handler answers why); a live invoice is
    kept; a spent one is replaced by a new pending payment. Raises ``AmountOutOfRange`` (nothing written),
    ``ProviderUnavailable`` (a return URL that is not https, or Alifpay did not create the invoice: nothing is
    attached, the next tap tries again), ``OrderExpired`` (too little reservation left) and
    ``PaymentInProgress`` (a spent invoice that may still take money)."""
    now = timeutils.now()
    with transaction.atomic():
        order = services.lock_order(order_id)
        if order.status != enums.OrderStatus.AWAITING_PAYMENT or selectors.honoured_paid(order.pk):
            return
        if PROVIDER not in integration_modes.payable_providers():
            return
        if not selectors.is_payable(order, None, now, attaching=True):
            return
        flying = selectors.inflight_payment(order.pk, now)
        if flying is not None and flying.provider != PROVIDER:
            return
        pending = payment_selectors.active_payment(order.pk, enums.PaymentStatus.PENDING)
        if pending is not None and stored_link(pending, now) is not None:
            return
        check_amount(order.total)
        if not protocol.https_url(return_url):
            logger.error("alifpay.return_url_not_https %s", {"order_id": order.pk})
            raise ProviderUnavailable()
        renew = pending is not None and pending.provider == PROVIDER and bool(pending.transaction_id)
        payment = services.ensure_payable_payment(order.pk, PROVIDER, renew=renew, at=now)
        if not invoice_window_open(order, now):
            raise OrderExpired()
        scenario = services.fake_scenario(order, PROVIDER)
    try:
        with locks.alifpay_pay_lock(order_id):
            current = payment_selectors.get_payment(payment.id)
            if current is None or current.status != enums.PaymentStatus.PENDING or current.transaction_id:
                return  # another tap created it (or the payment moved on) meanwhile
            _create(order_id, current, scenario, return_url=return_url)
    except locks.AlifpayBusy:
        return  # another tap is creating the invoice right now; the handler answers what is stored


def check_amount(som: int) -> None:
    """409 ``amount_out_of_range`` (``details {provider, min, max}`` in so'm) for an amount Alifpay does not
    take per charge."""
    if not protocol.som_in_range(som):
        raise AmountOutOfRange(
            details={"provider": PROVIDER, "min": protocol.MIN_SOM, "max": protocol.MAX_SOM},
            params={"provider": selectors.provider_brand(PROVIDER)},
        )


def _create(
    order_id: int, payment: payment_selectors.PaymentRow, scenario: dict[str, Any], *, return_url: str
) -> None:
    timeout = int(settings.ALIFPAY_INVOICE_TIMEOUT_SECS)
    try:
        invoice = get_alifpay(scenario).create_invoice(
            amount_tiyin=protocol.to_tiyin(payment.amount),
            title=PRODUCT_NAME.format(order_id=order_id),
            redirect_url=return_url,
            cancel_url=return_url,
            webhook_url=webhook_url(order_id),
            timeout=timeout,
            meta={"order_id": order_id, "payment_id": payment.id},
        )
    except AlifpayRejected as exc:
        logger.error("alifpay.create_rejected %s", {"payment_id": payment.id, "code": exc.code})
        raise ProviderUnavailable() from exc
    except AlifpayUnavailable as exc:
        # nothing is attached: an invoice created with a lost answer is held by nobody (its timeout ends it)
        logger.warning("alifpay.create_unavailable %s", {"payment_id": payment.id, "sent": exc.sent})
        raise ProviderUnavailable() from exc
    created_at = timeutils.now()
    # never earlier than the invoice really ends: our clock after the answer, Alifpay's own created_at (when
    # it is later: clock skew) and the longer of the timeout we asked for and the one it reports
    start = max(created_at, invoice.created_at) if invoice.created_at is not None else created_at
    expires_at = start + timedelta(seconds=max(timeout, invoice.timeout))
    with transaction.atomic():
        order = services.lock_order(order_id)
        current = payment_selectors.get_payment(payment.id)
        if (
            current is None
            or current.status != enums.PaymentStatus.PENDING
            or current.transaction_id
            or order.status != enums.OrderStatus.AWAITING_PAYMENT
        ):
            # the order moved on while Alifpay answered: nobody gets this invoice's link, so it is never paid
            logger.warning("alifpay.invoice_unused %s", {"payment_id": payment.id, "order_id": order_id})
            return
        payment_services.attach_transaction(
            payment.id,
            invoice.id,
            {
                "invoice_created_at": created_at.isoformat(),
                "invoice_expires_at": expires_at.isoformat(),
                "checkout_url": protocol.checkout_url(str(settings.ALIFPAY_CHECKOUT_BASE_URL), invoice.id),
                "ref": payment_ref.build(order_id),
            },
        )


# --- outcome ------------------------------------------------------------------------------------------------


def _alert(event: str, details: dict[str, Any], scope: str) -> None:
    logger.error("%s %s", event, details)
    transaction.on_commit(lambda: alerts.alert(event, details, scope=scope), robust=True)


def _paid_amount(status: InvoiceStatus) -> int | None:
    """The amount (tiyin) Alifpay says was paid: the payment's own when it has one, else the invoice price."""
    return status.payment_amount if status.payment_amount is not None else status.price


def apply_status(payment_id: int, status: InvoiceStatus, *, now: datetime | None = None) -> str:
    """Apply a fresh ``getInvoice`` to the payment under the Order lock — the single decision point; returns
    what happened (``paid`` | ``late_capture`` | ``failed`` | ``refunded`` | ``reverted`` | ``unchanged`` |
    ``mismatch``) for logs and tests."""
    first = payment_selectors.get_payment(payment_id)
    if first is None or first.provider != PROVIDER:
        return "unchanged"
    with transaction.atomic():
        order = services.lock_order(first.order_id)
        instant = now or timeutils.now()
        payment = payment_selectors.get_payment(payment_id)
        assert payment is not None  # noqa: S101 - payments are never deleted
        if status.id.lower() != (payment.transaction_id or "").lower():
            _alert(
                "alifpay.status_mismatch", {"payment_id": payment.id, "order_id": order.pk}, str(payment.id)
            )
            return "mismatch"
        previous = payment.provider_state.get("alifpay_status")
        payment_services.merge_provider_state(
            payment.id, {"alifpay_status": status.payment_status, "checked_at": instant.isoformat()}
        )
        if payment.status in (enums.PaymentStatus.PENDING, enums.PaymentStatus.FAILED):
            return _apply_unpaid(order, payment, status, instant, previous)
        if payment.status == enums.PaymentStatus.PAID:
            return _apply_paid(order, payment, status, instant)
        return "unchanged"


def _apply_unpaid(
    order: Order, payment: payment_selectors.PaymentRow, status: InvoiceStatus, now: datetime, previous: Any
) -> str:
    txn = payment.transaction_id or ""
    paid_status = status.payment_status
    if paid_status == protocol.SUCCEEDED:
        if not protocol.matches_som(_paid_amount(status), payment.amount):
            _alert(
                "alifpay.status_mismatch", {"payment_id": payment.id, "order_id": order.pk}, str(payment.id)
            )
            return "mismatch"
        raw = {"completed_at": now.isoformat(), "alifpay_payment_id": status.payment_id or ""}
        case = services.late_capture_case(order, payment, now)
        if case is None:
            services.mark_paid(order.pk, payment.id, PROVIDER, txn, now, raw=raw)
            return "paid"
        services.record_late_capture(order.pk, payment.id, PROVIDER, txn, case=case, at=now, raw=raw)
        return "late_capture"
    over = alifpay_invoice_over(payment.provider_state, now)
    if payment.status != enums.PaymentStatus.PENDING:
        if over and paid_status not in protocol.IN_PROGRESS_STATUSES:
            payment_services.merge_provider_state(payment.id, {"final_checked": True})
        return "unchanged"
    if not over:
        return "unchanged"  # a failed attempt is never final while the invoice can still be paid
    failure = paid_status if paid_status is not None else previous
    code = "declined" if failure in protocol.FAILED_STATUSES else "invoice_expired"
    services.fail_payment_effects(order.pk, payment.id, code, now, provider_txn_id=txn)
    payment_services.merge_provider_state(payment.id, {"final_checked": True})
    return "failed"


def _apply_paid(
    order: Order, payment: payment_selectors.PaymentRow, status: InvoiceStatus, now: datetime
) -> str:
    if status.payment_status not in protocol.REVERSAL_STATUSES:
        return "unchanged"
    open_refunds = list(
        Refund.objects.filter(payment_id=payment.id, state__in=OPEN_REFUND_STATES).order_by("id")
    )
    if not open_refunds:
        # the money is going back and we did not ask for it: leave the state for staff
        _alert(
            "alifpay.reverted_after_paid",
            {"payment_id": payment.id, "order_id": order.pk, "status": status.payment_status},
            str(payment.id),
        )
        return "reverted"
    if status.payment_status != protocol.REVERTED:
        return "unchanged"
    closed = False
    for refund in open_refunds:
        if refund.state == enums.RefundState.SUBMITTING:
            _close_refund(order, refund.pk, status.payment_id or "", now)
            closed = True
    return "refunded" if closed else "unchanged"


def _close_refund(order: Order, refund_id: int, provider_refund_id: str, now: datetime) -> None:
    result = payment_services.mark_succeeded(
        refund_id, now, provider_refund_id=provider_refund_id, provider_state={"done": True}
    )
    services.record_refund_outcome(order, result, at=now)


def sync_payment(payment_id: int) -> str:
    """Ask Alifpay for the payment's invoice (no lock held) and apply it. A transport failure raises (the
    outbox retries the ``alifpay.sync_invoice`` message; the reconciler asks again)."""
    payment = payment_selectors.get_payment(payment_id)
    if payment is None or payment.provider != PROVIDER or not payment.transaction_id:
        return "unchanged"
    if integration_modes.callbacks_refused(PROVIDER):
        return "unchanged"  # a fake under the production settings honours no capture
    order = Order.objects.get(pk=payment.order_id)
    port = get_alifpay(services.fake_scenario(order, PROVIDER))
    try:
        status = port.get_invoice(payment.transaction_id)
    except AlifpayNotProcessed as exc:
        raise outbox.RetryLater(timedelta(seconds=30), str(exc)) from exc
    except AlifpayRejected as exc:
        logger.warning("alifpay.status_rejected %s", {"payment_id": payment.id, "code": exc.code})
        return "unchanged"
    return apply_status(payment.id, status)


def enqueue_sync(payment_id: int, key: str) -> None:
    outbox.enqueue(
        topics.ALIFPAY_SYNC_INVOICE,
        {"payment_id": payment_id},
        dedupe_key=topics.alifpay_sync_invoice_key(payment_id, key),
    )


# --- reconcile ----------------------------------------------------------------------------------------------


def reconcile(now: datetime | None = None) -> dict[str, int]:
    """The beat (``commerce.reconcile_alifpay``): sync pending Alifpay payments, those we failed within
    :data:`LATE_WINDOW`, those paid within :data:`REVERSAL_WINDOW` and the payments of ``submitting``
    refunds; look again at refunds that were not finished. Counts only."""
    if integration_modes.callbacks_refused(PROVIDER):
        return {"payments": 0, "refunds": 0}
    instant = now or timeutils.now()
    with_invoice = Payment.objects.filter(provider=PROVIDER).exclude(provider_txn_id="")
    payments = set(with_invoice.filter(status=enums.PaymentStatus.PENDING).values_list("id", flat=True))
    payments |= {
        pk
        for pk, state in with_invoice.filter(
            status=enums.PaymentStatus.FAILED, failed_at__gte=instant - LATE_WINDOW
        ).values_list("id", "provider_state")
        if not (isinstance(state, dict) and state.get("final_checked"))
    }
    payments |= set(
        with_invoice.filter(
            status=enums.PaymentStatus.PAID, confirmed_at__gte=instant - REVERSAL_WINDOW
        ).values_list("id", flat=True)
    )
    refunds = list(
        Refund.objects.filter(payment__provider=PROVIDER, state=enums.RefundState.SUBMITTING).values_list(
            "id", "payment_id", "provider_state", "last_attempt_at"
        )
    )
    payments |= {payment_id for _, payment_id, _, _ in refunds}
    for payment_id in sorted(payments):
        _run(lambda payment_id=payment_id: sync_payment(payment_id), f"payment {payment_id}")
    for refund_id, _, state, last_attempt in refunds:
        accepted = isinstance(state, dict) and state.get("accepted_at")
        if accepted:
            if last_attempt is not None and last_attempt < instant - REFUND_STUCK_AFTER:
                logger.warning("alifpay.refund_slow %s", {"refund_id": refund_id})
            continue
        if last_attempt is None or last_attempt < instant - REFUND_RESEND_AFTER:
            refund = payment_selectors.get_refund(refund_id)
            if refund is not None and refund.state == enums.RefundState.SUBMITTING:
                _run(lambda refund=refund: submit_refund(refund), f"refund {refund_id}")
    return {"payments": len(payments), "refunds": len(refunds)}


def _run(step: Any, what: str) -> None:
    try:
        step()
    except outbox.RetryLater, AlifpayUnavailable:
        logger.info("alifpay.reconcile: %s deferred (Alifpay unavailable)", what)
    except Exception:
        logger.exception("alifpay.reconcile: %s failed", what)


# --- refunds ------------------------------------------------------------------------------------------------


def _claim(refund: payment_selectors.RefundRow) -> payment_services.RefundResult | None:
    try:
        if refund.state == enums.RefundState.REQUESTED:
            return payment_services.mark_submitting(refund.id, timeutils.now())
        return payment_services.mark_submitting(
            refund.id,
            timeutils.now(),
            expected_state=enums.RefundState.SUBMITTING,
            expected_attempts=refund.attempts,
            resubmit_after=REFUND_RESEND_AFTER,
        )
    except payment_services.StaleRefundClaim as exc:
        logger.info("alifpay.refund: not claiming refund %s: %s", refund.id, exc)
        return None


def _fail(refund_id: int, order_id: int, code: str, message: str, attempt: int) -> None:
    with transaction.atomic():
        order = services.lock_order(order_id)
        result = payment_services.mark_failed(
            refund_id, code, message, timeutils.now(), expected_attempts=attempt
        )
        if result.changed:
            services.record_refund_outcome(order, result, at=timeutils.now())


def _succeed(refund_id: int, order_id: int, provider_refund_id: str) -> None:
    with transaction.atomic():
        order = services.lock_order(order_id)
        _close_refund(order, refund_id, provider_refund_id, timeutils.now())


def _accepted(refund_id: int) -> None:
    """Alifpay is reverting the payment (``PENDING_REVERSAL``): the refund stays ``submitting`` until the
    status sync sees ``REVERTED``."""
    payment_services.merge_refund_state(refund_id, {"accepted_at": timeutils.now().isoformat()})
    refund = payment_selectors.get_refund(refund_id)
    if refund is not None:
        enqueue_sync(refund.payment_id, f"refund:{refund_id}")


def submit_refund(refund: payment_selectors.RefundRow) -> None:
    """The Alifpay branch of ``refund.submit`` (module docstring). The caller checked that the refund is
    ``requested`` / ``submitting`` and its payment ``paid``."""
    stored = Refund.objects.get(pk=refund.id)
    if refund.state == enums.RefundState.SUBMITTING and stored.provider_state.get("accepted_at"):
        return  # Alifpay is reverting it: the status sync closes it
    if integration_modes.callbacks_refused(PROVIDER):
        if refund.state == enums.RefundState.REQUESTED:
            payment_services.mark_manual_required(
                refund.id, timeutils.now(), reason=enums.RefundManualReason.ALIFPAY_FAKE
            )
        else:
            result = payment_services.mark_unknown(
                refund.id,
                "alifpay fake: refund outcome unknown",
                timeutils.now(),
                expected_attempts=refund.attempts,
            )
            if result.changed:
                with transaction.atomic():
                    order = services.lock_order(refund.order_id)
                    services.record_refund_outcome(order, result, at=timeutils.now())
        return
    invoice_id = refund.provider_payment_ref
    order = Order.objects.get(pk=refund.order_id)
    port = get_alifpay(services.fake_scenario(order, PROVIDER))
    # never sent blind: a transport error here raises (the refund stays as it is, the outbox tries again)
    current = port.get_invoice(invoice_id)
    outcome = current.payment_status
    if outcome in protocol.REVERSAL_STATUSES:
        if refund.state == enums.RefundState.REQUESTED and _claim(refund) is None:
            return
        _after_status(refund, current)
        return
    claim = _claim(refund)
    if claim is None:
        return
    if outcome != protocol.SUCCEEDED:
        # we hold the payment as paid, Alifpay shows no capture: nothing to refund, staff look at it
        _alert(
            "alifpay.refund_unexpected_status",
            {"refund_id": refund.id, "payment_id": refund.payment_id, "status": outcome},
            str(refund.id),
        )
        result = payment_services.mark_unknown(
            refund.id,
            "alifpay shows no succeeded payment",
            timeutils.now(),
            expected_attempts=claim.attempts,
        )
        if result.changed:
            with transaction.atomic():
                locked = services.lock_order(refund.order_id)
                services.record_refund_outcome(locked, result, at=timeutils.now())
        return
    try:
        answer = port.refund_invoice(invoice_id)
    except AlifpayNotProcessed as exc:
        payment_services.release_claim(refund.id, str(exc), timeutils.now(), expected_attempts=claim.attempts)
        raise
    except AlifpayUnavailable:
        # may have reached Alifpay: stays submitting; the reconciler reads the invoice again (never a blind
        # resend)
        logger.warning("alifpay.refund_unavailable %s", {"refund_id": refund.id})
        payment_services.merge_refund_state(refund.id, {"sent_unknown_at": timeutils.now().isoformat()})
        return
    except AlifpayRejected as exc:
        _rejected(refund, port, exc, claim.attempts)
        return
    if answer.payment_status in protocol.REVERSAL_STATUSES:
        _after_status(refund, answer)
        return
    # an answer that shows neither: the outcome is unknown, the reconciler reads the invoice again
    payment_services.merge_refund_state(refund.id, {"sent_unknown_at": timeutils.now().isoformat()})


def _after_status(refund: payment_selectors.RefundRow, status: InvoiceStatus) -> None:
    if status.payment_status == protocol.REVERTED:
        _succeed(refund.id, refund.order_id, status.payment_id or "")
    else:
        _accepted(refund.id)


def _rejected(refund: payment_selectors.RefundRow, port: Any, exc: AlifpayRejected, attempt: int) -> None:
    """Alifpay refused the refund: a duplicate (1105) or a refused one (1007) may mean the payment is already
    reverting, so the invoice is read again before the refund is failed."""
    try:
        current = port.get_invoice(refund.provider_payment_ref)
    except AlifpayUnavailable, AlifpayRejected:
        logger.warning("alifpay.refund_refused_unverified %s", {"refund_id": refund.id, "code": exc.code})
        payment_services.merge_refund_state(refund.id, {"sent_unknown_at": timeutils.now().isoformat()})
        return
    if current.payment_status in protocol.REVERSAL_STATUSES:
        _after_status(refund, current)
        return
    _fail(refund.id, refund.order_id, f"alifpay_{exc.code}"[:32], exc.message, attempt)
    _alert("alifpay.refund_refused", {"refund_id": refund.id, "code": exc.code}, str(refund.id))


__all__ = [
    "LATE_WINDOW",
    "REVERSAL_WINDOW",
    "apply_status",
    "check_amount",
    "enqueue_sync",
    "invoice_window_open",
    "prepare_invoice",
    "reconcile",
    "stored_link",
    "submit_refund",
    "sync_payment",
    "webhook_url",
]
