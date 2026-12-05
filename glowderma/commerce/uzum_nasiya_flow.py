"""The Uzum Nasiya flows of an order (docs/integrations/uzum-nasiya.md): who may buy, the cart and the
installment plans, start a payment (a contract the customer signs in Nasiya's WebView), learn its outcome,
reconcile, refund.

Uzum Nasiya sells in installments and pays us once a **contract** is active. It never calls us: the customer
signs in Nasiya's WebView (``webview_path``), **we** read ``contracts/check-status`` and, once the contract is
signed, send ``confirm`` (it becomes active and Nasiya pays us). A contract nobody signs is cancelled (full
cancel only); a refund is the cancel of the contract.

**Eligibility** (:func:`eligibility`): the customer's own phone (never the order's recipient phone) is looked
up at Nasiya; only a ``verified`` buyer that ``can_buy`` gets plans, and registration (``needs_registration``)
happens in Nasiya's own WebView, can take hours and so happens before the customer commits to an order.

**Cart** (:func:`build_cart` / :func:`build_lines`): Nasiya prices a contract by its lines, so the order's
items, delivery fee and cashback become lines whose ``sum(price * amount)`` is exactly ``Order.total``.

**Starting a payment** (:func:`prepare_contract`, before ``PayView``'s ``@idempotent`` transaction; no row
lock is held while Nasiya answers): one contract per payment row. While its sign window is open the stored
WebView link is handed out again for the same tariff. Another tariff (or a spent window) cancels the
unsigned contract at Nasiya first, fails that row ``superseded`` and creates a new payment row and
contract; a contract that is signed, in moderation or active is never replaced (409
``payment_in_progress``). ``POST /orders`` has no
idempotency key and there is no lookup by our order reference: a create whose answer was lost may have made a
contract nobody holds a link to (alert ``uzum_nasiya.create_unknown``; staff cancel it in the Nasiya cabinet),
and a new create is allowed only after the sign window has passed.

**Learning the outcome** (:func:`sync_payment`): ``contracts/check-status`` is read with no lock held and
:func:`apply_status` decides under the Order lock — the single decision point. ``active`` honours the capture
(``mark_paid``) or records it as a late capture with an automatic refund (``late_capture_case``); ``signed but
unconfirmed`` is confirmed outside the lock (``confirm``: 0 or 4010 mean active, 4009 is read again next
round); ``moderation`` stays pending and in flight; ``cancelled`` fails the payment; an unsigned contract past
its ``sign_deadline`` (or of an order that is no longer payable) is cancelled first and only then failed — if
the cancel fails the payment stays pending, because the contract might still be signed.

**Reconcile** (:func:`reconcile`, beat ``commerce-reconcile-uzum-nasiya``): pending payments with a contract,
payments we failed within :data:`LATE_WINDOW` whose contract is not known to be cancelled (a late activation)
and refunds still ``submitting``.

**Refunds** (:func:`submit_refund`): ``cancel_contract``. ``contracts/check-status`` is read before every
send, so a contract Nasiya already cancelled is never cancelled again; a refused cancel (4009 / 4005 / 4004:
delivered, active too long, unknown) becomes ``manual_required`` (``uzum_nasiya_cancel_refused``).

Logs carry ids and codes only — never a phone number, a WebView link or a token.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.conf import settings
from django.db import transaction

from glowderma.accounts import services as account_services
from glowderma.accounts.models import Customer
from glowderma.commerce import locks, selectors, services, state, topics
from glowderma.commerce.models import Order
from glowderma.core import alerts, enums, integration_modes, outbox, timeutils
from glowderma.core.api.exceptions import (
    AlreadyPaid,
    NasiyaRefused,
    NasiyaRegistrationRequired,
    NasiyaTariffUnavailable,
    NotPayable,
    OrderExpired,
    PaymentInProgress,
    ProviderUnavailable,
)
from glowderma.integrations.uzum_nasiya import protocol
from glowderma.integrations.uzum_nasiya.ports import (
    BUYER_NEEDS_REGISTRATION,
    Buyer,
    CalcLine,
    ContractLine,
    ContractStatus,
    NasiyaRejected,
    NasiyaUnavailable,
    NasiyaUnexpectedAnswer,
    Tariff,
    UzumNasiya,
)
from glowderma.integrations.uzum_nasiya.registry import get_uzum_nasiya
from glowderma.payments import selectors as payment_selectors
from glowderma.payments import services as payment_services
from glowderma.payments.models import NASIYA_SETTLE_MARGIN, OPEN_REFUND_STATES, Payment, Refund

logger = logging.getLogger(__name__)

PROVIDER = enums.PaymentProvider.UZUM_NASIYA.value
# How long after we failed a Nasiya payment the reconciler still asks Nasiya about it (a late activation).
LATE_WINDOW = timedelta(hours=24)
# A refund claimed without a final answer is looked at again (and, if still not cancelled, sent) after the
# outbox lease.
REFUND_RESEND_AFTER = timedelta(minutes=5)
# The return page asks for a sync at most this often per payment (outbox dedupe bucket).
POLL_BUCKET_SECONDS = 15
# The delivery fee is a cart line of its own (it is part of ``Order.total``); ``orders/calculate`` wants a
# product id on every line, a contract line may go without one.
DELIVERY_LINE_NAME = "Yetkazib berish"
DELIVERY_PRODUCT_ID = 0
# ``contract_status`` values that mean the contract was activated (money is ours): active, overdue 60+ / 30+
# and closed.
ACTIVATED_STATUSES = frozenset(
    {
        protocol.CONTRACT_ACTIVE,
        protocol.CONTRACT_OVERDUE_60,
        protocol.CONTRACT_OVERDUE_30,
        protocol.CONTRACT_CLOSED,
    }
)
# A refused cancel (the contract is past what Nasiya cancels, or it does not know it): staff settle it.
CANCEL_REFUSED_CODES = frozenset(
    {str(protocol.RC_BAD_STATUS), str(protocol.RC_INVALID_CONTRACT), str(protocol.RC_CONTRACT_NOT_FOUND)}
)


# --- cart ---------------------------------------------------------------------------------------------------


class CartNotRepresentable(ValueError):
    """The order cannot be written as Nasiya lines that add up to its total."""


@dataclass(frozen=True, slots=True)
class CartItem:
    product_id: int
    name: str
    quantity: int
    unit_price: int


@dataclass(frozen=True, slots=True)
class CartLine:
    """One contract line: ``price`` is the unit price in so'm; ``product_id`` is ``None`` for delivery."""

    name: str
    price: int
    amount: int
    product_id: int | None = None


def build_cart(items: Sequence[CartItem], *, delivery_fee: int, cashback_used: int) -> list[CartLine]:
    """The lines of a contract for ``items`` + ``delivery_fee`` − ``cashback_used`` (a pure function).

    One line per item (a delivery line when ``delivery_fee > 0``); the cashback is a discount on the goods and
    is spread over the item lines proportionally to their gross amount (integer division), the rounding
    remainder going to the largest line that has room (ties: the earlier one). A line whose net amount is not
    a multiple of its quantity is split in two lines of ``base`` and ``base + 1`` so the sum stays exact (a
    net amount below the quantity becomes one unit); a line that nets to zero is left out. Every price is a
    positive whole number of so'm and ``sum(price * amount)`` equals the total exactly, else
    :class:`CartNotRepresentable`."""
    if delivery_fee < 0 or cashback_used < 0:
        raise CartNotRepresentable("negative delivery fee or cashback")
    gross = [item.quantity * item.unit_price for item in items]
    subtotal = sum(gross)
    if cashback_used > subtotal:
        raise CartNotRepresentable("the cashback exceeds the goods")
    shares = [cashback_used * amount // subtotal if subtotal else 0 for amount in gross]
    remainder = cashback_used - sum(shares)
    for index in sorted(range(len(gross)), key=lambda k: (-gross[k], k)):
        if remainder == 0:
            break
        take = min(gross[index] - shares[index], remainder)
        shares[index] += take
        remainder -= take
    if remainder:
        raise CartNotRepresentable("the cashback cannot be spread")
    lines: list[CartLine] = []
    for item, amount, share in zip(items, gross, shares, strict=True):
        net = amount - share
        if net == 0:
            continue
        base, extra = divmod(net, item.quantity)
        if extra == 0:
            lines.append(CartLine(item.name, base, item.quantity, item.product_id))
        elif base == 0:
            lines.append(CartLine(item.name, net, 1, item.product_id))
        else:
            lines.append(CartLine(item.name, base, item.quantity - extra, item.product_id))
            lines.append(CartLine(item.name, base + 1, extra, item.product_id))
    if delivery_fee > 0:
        lines.append(CartLine(DELIVERY_LINE_NAME, delivery_fee, 1, None))
    total = subtotal + delivery_fee - cashback_used
    if not lines or any(line.price <= 0 or line.amount <= 0 for line in lines):
        raise CartNotRepresentable("a line is not a positive price and quantity")
    if sum(line.price * line.amount for line in lines) != total:
        raise CartNotRepresentable("the lines do not add up to the total")
    return lines


def build_lines(order: Order) -> list[CartLine]:
    """:func:`build_cart` of the order's items; the sum is checked against ``Order.total``."""
    items = [
        CartItem(row.product_id, row.name, row.quantity, row.unit_price)
        for row in sorted(order.items.all(), key=lambda row: row.position)
    ]
    lines = build_cart(items, delivery_fee=order.delivery_fee, cashback_used=order.cashback_used)
    if sum(line.price * line.amount for line in lines) != order.total:
        raise CartNotRepresentable("the lines do not add up to the order total")
    return lines


def _calc_lines(lines: Sequence[CartLine]) -> list[CalcLine]:
    return [
        CalcLine(
            product_id=line.product_id if line.product_id is not None else DELIVERY_PRODUCT_ID,
            price=line.price,
            amount=line.amount,
        )
        for line in lines
    ]


def _contract_lines(lines: Sequence[CartLine]) -> list[ContractLine]:
    return [
        ContractLine(name=line.name, price=line.price, amount=line.amount, product_id=line.product_id)
        for line in lines
    ]


# --- eligibility and tariffs --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Eligibility:
    """``category`` (``verified`` | ``needs_registration`` | ``refused``), Nasiya's own ``status`` code,
    ``can_buy``, the available limit ``balance`` in whole so'm and the registration WebView (only for
    ``needs_registration``)."""

    category: str
    status: int
    can_buy: bool
    balance: int | None
    registration_url: str | None


def _som(value: Decimal | None) -> int | None:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP)) if value is not None else None


def _check_buyer(port: UzumNasiya, phone: str) -> Buyer:
    try:
        return port.check_buyer(phone)
    except NasiyaUnavailable as exc:
        logger.warning("uzum_nasiya.buyer_unavailable %s", {"sent": exc.sent})
        raise ProviderUnavailable() from exc
    except NasiyaRejected as exc:
        logger.error("uzum_nasiya.buyer_rejected %s", {"code": exc.code})
        raise ProviderUnavailable() from exc


def _eligibility_of(buyer: Buyer) -> Eligibility:
    return Eligibility(
        category=buyer.category,
        status=buyer.status,
        can_buy=buyer.can_buy,
        balance=_som(buyer.balance),
        registration_url=buyer.webview if buyer.category == BUYER_NEEDS_REGISTRATION else None,
    )


def eligibility(customer: Customer, *, scenario: dict[str, Any] | None = None) -> Eligibility:
    """Whether the customer may buy in installments (module docstring). Needs the customer's own verified
    phone (409 ``phone_required``); Nasiya unreachable → 503 ``provider_unavailable``."""
    account_services.require_phone(customer)
    return _eligibility_of(_check_buyer(get_uzum_nasiya(scenario), str(customer.phone)))


def _require_buyer(buyer: Buyer) -> None:
    """409 for a buyer that cannot buy: registration first (``nasiya_registration_required``, the WebView in
    ``details``) or refused (``nasiya_refused``)."""
    if buyer.can_buy:
        return
    if buyer.category == BUYER_NEEDS_REGISTRATION:
        raise NasiyaRegistrationRequired(
            details={"registration_url": buyer.webview, "status": buyer.status},
        )
    raise NasiyaRefused(details={"status": buyer.status})


def _lines_or_refuse(order: Order) -> list[CartLine]:
    try:
        return build_lines(order)
    except CartNotRepresentable as exc:
        logger.error("uzum_nasiya.cart_not_representable %s", {"order_id": order.pk})
        raise NasiyaTariffUnavailable() from exc


def _tariffs_of(port: UzumNasiya, buyer: Buyer, lines: Sequence[CartLine]) -> list[Tariff]:
    assert buyer.buyer_id is not None  # noqa: S101 - can_buy
    try:
        return port.calculate(buyer.buyer_id, _calc_lines(lines))
    except NasiyaUnavailable as exc:
        logger.warning("uzum_nasiya.calculate_unavailable %s", {"sent": exc.sent})
        raise ProviderUnavailable() from exc
    except NasiyaRejected as exc:
        logger.error("uzum_nasiya.calculate_rejected %s", {"code": exc.code})
        raise ProviderUnavailable() from exc


def _payable_order(order: Order, now: datetime) -> None:
    if order.status == enums.OrderStatus.CANCELLED:
        raise NotPayable()
    if order.status in state.PAID_STATUSES or selectors.honoured_paid(order.pk):
        raise AlreadyPaid()
    if not selectors.is_payable(order, None, now, attaching=True):
        raise OrderExpired()
    if PROVIDER not in integration_modes.payable_providers():
        raise ProviderUnavailable()


@dataclass(frozen=True, slots=True)
class TariffOffer:
    order_id: int
    amount: int
    tariffs: list[dict[str, Any]]


def tariff_view(tariff: Tariff) -> dict[str, Any]:
    """One plan for the API: money in whole so'm, ``error_message`` says why a plan is not available."""
    return {
        "tariff": tariff.tariff,
        "name": tariff.tariff_name,
        "title_uz": tariff.title_uz,
        "title_ru": tariff.title_ru,
        "period_months": tariff.period_months,
        "available": tariff.available,
        "error_message": tariff.error_message,
        "month": _som(tariff.month),
        "total": _som(tariff.total),
        "deposit": _som(tariff.deposit),
        "first_payment_date": tariff.first_payment_date,
    }


def tariffs(order: Order, customer: Customer) -> TariffOffer:
    """The installment plans of an ``awaiting_payment`` order of the customer, all of them (an unavailable one
    carries its ``error_message``). 409 ``nasiya_registration_required`` / ``nasiya_refused`` for a buyer that
    cannot buy; 503 when Nasiya cannot be asked; 409 ``nasiya_tariff_unavailable`` for a cart Nasiya cannot be
    given."""
    account_services.require_phone(customer)
    _payable_order(order, timeutils.now())
    scenario = services.fake_scenario(order, PROVIDER)
    port = get_uzum_nasiya(scenario)
    buyer = _check_buyer(port, str(customer.phone))
    _require_buyer(buyer)
    lines = _lines_or_refuse(order)
    plans = _tariffs_of(port, buyer, lines)
    return TariffOffer(order.pk, order.total, [tariff_view(plan) for plan in plans])


# --- start a payment ----------------------------------------------------------------------------------------


def _state_instant(state_: dict[str, Any], key: str) -> datetime | None:
    raw = state_.get(key)
    if isinstance(raw, str) and raw:
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            return None
    return None


def sign_timeout() -> timedelta:
    return timedelta(seconds=int(settings.UZUM_NASIYA_SIGN_TIMEOUT_SECS))


def min_sign_window() -> timedelta:
    return timedelta(seconds=int(settings.UZUM_NASIYA_MIN_SIGN_SECS))


def sign_deadline_for(order: Order, created_at: datetime) -> datetime | None:
    """The sign deadline of a contract created at ``created_at``: the sign timeout, clamped so that the
    deadline plus the settle margin ends inside the reservation's grace (``None`` without a reservation)."""
    expires = order.reservation_expires_at
    if expires is None:
        return None
    grace = timedelta(seconds=int(settings.PAYMENT_IN_FLIGHT_GRACE_SECONDS))
    return min(created_at + sign_timeout(), expires + grace - NASIYA_SETTLE_MARGIN)


def contract_window_open(order: Order, now: datetime) -> bool:
    """Whether a contract created now would leave the customer at least ``UZUM_NASIYA_MIN_SIGN_SECS`` to
    sign (the deadline is clamped to the reservation, :func:`sign_deadline_for`)."""
    deadline = sign_deadline_for(order, now)
    return deadline is not None and deadline - now >= min_sign_window()


def stored_link(payment: payment_selectors.PaymentRow, tariff: str | None, now: datetime) -> str | None:
    """The payment's signing WebView while its sign window is open and (when given) it is on ``tariff``,
    else ``None``."""
    state_ = payment.provider_state if isinstance(payment.provider_state, dict) else {}
    url = state_.get("webview_path")
    if payment.provider != PROVIDER or payment.status != enums.PaymentStatus.PENDING:
        return None
    if (
        not payment.transaction_id
        or state_.get("contract_cancelled_at")
        or not isinstance(url, str)
        or not url
    ):
        return None
    deadline = _state_instant(state_, "sign_deadline")
    if deadline is None or now >= deadline:
        return None
    if tariff is not None and state_.get("tariff") != tariff:
        return None
    return url


def _create_unknown_blocks(payment: payment_selectors.PaymentRow, now: datetime) -> bool:
    """A create whose answer was lost may have made a contract: no new create until its sign window (and the
    margin) has passed."""
    unknown = _state_instant(payment.provider_state, "create_unknown_at")
    return unknown is not None and now < unknown + sign_timeout() + NASIYA_SETTLE_MARGIN


def _can_start(order: Order, now: datetime) -> bool:
    """Whether a contract may be started for the order now (an order the pay handler refuses is left alone:
    the handler answers why)."""
    if order.status != enums.OrderStatus.AWAITING_PAYMENT or selectors.honoured_paid(order.pk):
        return False
    if PROVIDER not in integration_modes.payable_providers():
        return False
    if not selectors.is_payable(order, None, now, attaching=True):
        return False
    flying = selectors.inflight_payment(order.pk, now)
    return flying is None or flying.provider == PROVIDER


def _alert(event: str, details: dict[str, Any], scope: str) -> None:
    logger.error("%s %s", event, details)
    transaction.on_commit(lambda: alerts.alert(event, details, scope=scope), robust=True)


def _in_progress(payment: payment_selectors.PaymentRow) -> PaymentInProgress:
    return PaymentInProgress(
        details={"provider": payment.provider, "order_id": payment.order_id},
        params={"provider": selectors.provider_brand(payment.provider)},
    )


def prepare_contract(order_id: int, *, customer: Customer, tariff: str, return_url: str) -> None:
    """Create the order's Nasiya contract on ``tariff`` if it needs one — ``PayView.post`` runs it **before**
    its ``@idempotent`` transaction, holding no row lock while Nasiya answers (plan under the Order lock and
    commit, call Nasiya holding only the advisory lock ``uzum_nasiya:pay:{order_id}``, re-lock and record).
    Raises ``OrderExpired`` (the sign window would outlive the reservation's grace), 409
    ``nasiya_registration_required`` / ``nasiya_refused`` / ``nasiya_tariff_unavailable``,
    ``PaymentInProgress`` (a contract that is signed, in moderation or active), and ``ProviderUnavailable``
    (Nasiya could not be asked or did not create the contract: nothing is attached, or — for a create whose
    answer was lost — the payment waits out the sign window)."""
    now = timeutils.now()
    with transaction.atomic():
        order = services.lock_order(order_id)
        if not _can_start(order, now):
            return
        pending = payment_selectors.active_payment(order.pk, enums.PaymentStatus.PENDING)
        if pending is not None and stored_link(pending, tariff, now) is not None:
            return  # a second tap hands out the same link, whatever the buyer's limit is now
        if not contract_window_open(order, now):
            raise OrderExpired()
        if pending is not None and pending.provider == PROVIDER and _create_unknown_blocks(pending, now):
            raise ProviderUnavailable()
        lines = _lines_or_refuse(order)
        scenario = services.fake_scenario(order, PROVIDER)
    account_services.require_phone(customer)
    port = get_uzum_nasiya(scenario)
    buyer = _check_buyer(port, str(customer.phone))
    _require_buyer(buyer)
    chosen = next((plan for plan in _tariffs_of(port, buyer, lines) if plan.tariff == tariff), None)
    if chosen is None or not chosen.available:
        raise NasiyaTariffUnavailable()
    try:
        with locks.uzum_nasiya_pay_lock(order_id):
            _replace_and_create(
                order_id,
                port=port,
                buyer=buyer,
                chosen=chosen,
                lines=lines,
                return_url=return_url,
            )
    except locks.UzumNasiyaBusy:
        return  # another tap is creating the contract right now; the handler answers what is stored


def _replace_and_create(
    order_id: int,
    *,
    port: UzumNasiya,
    buyer: Buyer,
    chosen: Tariff,
    lines: Sequence[CartLine],
    return_url: str,
) -> None:
    now = timeutils.now()
    old: payment_selectors.PaymentRow | None = None
    with transaction.atomic():
        order = services.lock_order(order_id)
        if not _can_start(order, now):
            return
        pending = payment_selectors.active_payment(order.pk, enums.PaymentStatus.PENDING)
        if pending is not None and pending.provider == PROVIDER:
            if stored_link(pending, chosen.tariff, now) is not None:
                return  # another tap created it meanwhile
            if _create_unknown_blocks(pending, now):
                raise ProviderUnavailable()
            if pending.transaction_id or _state_instant(pending.provider_state, "create_unknown_at"):
                old = pending
    if old is not None and old.transaction_id:
        _cancel_superseded(old, port)  # no lock held (HTTP); raises while the contract may still be signed
    with transaction.atomic():
        order = services.lock_order(order_id)
        now = timeutils.now()
        if not _can_start(order, now):
            return
        if not contract_window_open(order, now):
            raise OrderExpired()
        if old is not None:
            current = payment_selectors.get_payment(old.id)
            if current is not None and current.status == enums.PaymentStatus.PENDING:
                if old.transaction_id:
                    payment_services.merge_provider_state(
                        old.id, {"contract_cancelled_at": now.isoformat(), "final_checked": True}
                    )
                payment_services.fail_payment(
                    old.id, "superseded" if old.transaction_id else "abandoned", now
                )
        payment = services.ensure_payable_payment(order.pk, PROVIDER, at=now)
        if payment.transaction_id:
            return  # the pending row already holds a contract (a race): the handler answers it
    _create(order_id, payment, port=port, buyer=buyer, chosen=chosen, lines=lines, return_url=return_url)


def _cancel_superseded(old: payment_selectors.PaymentRow, port: UzumNasiya) -> None:
    """Cancel the unsigned contract a new one replaces. A contract that is signed, in moderation, active or
    closed is never replaced (409 ``payment_in_progress``); a contract that cannot be read or cancelled right
    now is 503 (the old one may still be signed)."""
    contract_id = int(old.transaction_id or 0)
    try:
        current = port.contract_status(contract_id)
    except (NasiyaUnavailable, NasiyaRejected) as exc:
        logger.warning("uzum_nasiya.supersede_status_failed %s", {"payment_id": old.id})
        raise ProviderUnavailable() from exc
    if current.contract_status == protocol.CONTRACT_CANCELLED:
        return
    if current.contract_status != protocol.CONTRACT_UNCONFIRMED or current.is_signed:
        raise _in_progress(old)
    try:
        port.cancel_contract(contract_id)
    except NasiyaRejected as exc:
        logger.warning("uzum_nasiya.supersede_cancel_refused %s", {"payment_id": old.id, "code": exc.code})
        raise _in_progress(old) from exc
    except NasiyaUnavailable as exc:
        # sent or not, the contract is still unsigned as far as we know: read it again before going on
        try:
            after = port.contract_status(contract_id)
        except NasiyaUnavailable, NasiyaRejected:
            after = None
        if after is None or after.contract_status != protocol.CONTRACT_CANCELLED:
            logger.warning("uzum_nasiya.supersede_cancel_unavailable %s", {"payment_id": old.id})
            raise ProviderUnavailable() from exc


def _mark_create_unknown(payment_id: int, order_id: int, extra: dict[str, Any] | None = None) -> None:
    at = timeutils.now()
    payment_services.merge_provider_state(payment_id, {"create_unknown_at": at.isoformat(), **(extra or {})})
    _alert(
        "uzum_nasiya.create_unknown",
        {"payment_id": payment_id, "order_id": order_id, **(extra or {})},
        str(payment_id),
    )


def _create(
    order_id: int,
    payment: payment_selectors.PaymentRow,
    *,
    port: UzumNasiya,
    buyer: Buyer,
    chosen: Tariff,
    lines: Sequence[CartLine],
    return_url: str,
) -> None:
    assert buyer.buyer_id is not None  # noqa: S101 - can_buy
    ext_order_id = f"{settings.UZUM_NASIYA_ORDER_PREFIX}-{payment.id}-{secrets.token_hex(4)}"
    try:
        contract = port.create_contract(
            buyer_id=buyer.buyer_id,
            tariff=chosen.tariff,
            ext_order_id=ext_order_id,
            lines=_contract_lines(lines),
            callback_url=return_url,
        )
    except NasiyaRejected as exc:
        logger.error("uzum_nasiya.create_rejected %s", {"payment_id": payment.id, "code": exc.code})
        raise ProviderUnavailable() from exc
    except NasiyaUnexpectedAnswer as exc:
        _orphan(payment, port, exc.contract_id)
        raise ProviderUnavailable() from exc
    except NasiyaUnavailable as exc:
        logger.warning("uzum_nasiya.create_unavailable %s", {"payment_id": payment.id, "sent": exc.sent})
        if exc.sent:
            # the contract may exist at Nasiya and nobody holds a link to it (no idempotency, no lookup)
            _mark_create_unknown(payment.id, order_id)
        raise ProviderUnavailable() from exc
    created_at = timeutils.now()
    attached = False
    with transaction.atomic():
        order = services.lock_order(order_id)
        current = payment_selectors.get_payment(payment.id)
        if (
            current is not None
            and current.status == enums.PaymentStatus.PENDING
            and not current.transaction_id
            and order.status == enums.OrderStatus.AWAITING_PAYMENT
            and (deadline := sign_deadline_for(order, created_at)) is not None
        ):
            payment_services.attach_transaction(
                payment.id,
                str(contract.contract_id),
                {
                    "tariff": chosen.tariff,
                    "period_months": chosen.period_months,
                    "month": str(chosen.month),
                    "total_with_markup": str(chosen.total),
                    "deposit": str(chosen.deposit) if chosen.deposit is not None else None,
                    "first_payment_date": _day(chosen.first_payment_date),
                    "contract_created_at": created_at.isoformat(),
                    "sign_deadline": deadline.isoformat(),
                    "webview_path": contract.webview_path,
                    "ext_order_id": ext_order_id,
                },
            )
            attached = True
    if not attached:
        # the order moved on while Nasiya answered: nobody gets this contract's link, so it must not hold the
        # customer's limit
        logger.warning("uzum_nasiya.contract_unused %s", {"payment_id": payment.id, "order_id": order_id})
        _cancel_quietly(port, contract.contract_id, payment.id)


def _day(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _cancel_quietly(port: UzumNasiya, contract_id: int, payment_id: int) -> bool:
    try:
        port.cancel_contract(contract_id)
    except (NasiyaUnavailable, NasiyaRejected) as exc:
        logger.warning(
            "uzum_nasiya.orphan_cancel_failed %s",
            {"payment_id": payment_id, "contract_id": contract_id, "error": type(exc).__name__},
        )
        return False
    return True


def _orphan(payment: payment_selectors.PaymentRow, port: UzumNasiya, contract_id: int | None) -> None:
    """Nasiya answered a create with something unreadable: a named contract is cancelled (best effort), an
    unnamed one is treated as a lost answer. A contract we could not cancel is left for staff."""
    logger.warning(
        "uzum_nasiya.create_unexpected_answer %s", {"payment_id": payment.id, "contract_id": contract_id}
    )
    if contract_id is not None and _cancel_quietly(port, contract_id, payment.id):
        return
    extra = {"orphan_contract_id": contract_id} if contract_id is not None else None
    _mark_create_unknown(payment.id, payment.order_id, extra)


# --- outcome ------------------------------------------------------------------------------------------------


def apply_status(payment_id: int, status: ContractStatus, *, now: datetime | None = None) -> str:
    """Apply a fresh ``contracts/check-status`` to the payment under the Order lock — the single decision
    point; returns what happened (``paid`` | ``late_capture`` | ``failed`` | ``refunded`` | ``reverted`` |
    ``unchanged`` | ``mismatch``) or what the caller must do outside the lock (``confirm`` | ``cancel``)."""
    first = payment_selectors.get_payment(payment_id)
    if first is None or first.provider != PROVIDER:
        return "unchanged"
    with transaction.atomic():
        order = services.lock_order(first.order_id)
        instant = now or timeutils.now()
        payment = payment_selectors.get_payment(payment_id)
        assert payment is not None  # noqa: S101 - payments are never deleted
        if str(status.contract_id) != (payment.transaction_id or ""):
            _alert(
                "uzum_nasiya.status_mismatch",
                {"payment_id": payment.id, "order_id": order.pk},
                str(payment.id),
            )
            return "mismatch"
        payment_services.merge_provider_state(
            payment.id,
            {
                "nasiya_status": status.contract_status,
                "nasiya_signed": status.is_signed,
                "checked_at": instant.isoformat(),
            },
        )
        payment = payment_selectors.get_payment(payment_id)
        assert payment is not None  # noqa: S101
        if payment.status in (enums.PaymentStatus.PENDING, enums.PaymentStatus.FAILED):
            return _apply_unpaid(order, payment, status, instant)
        if payment.status == enums.PaymentStatus.PAID:
            return _apply_paid(order, payment, status, instant)
        return "unchanged"


def _apply_unpaid(
    order: Order, payment: payment_selectors.PaymentRow, status: ContractStatus, now: datetime
) -> str:
    txn = payment.transaction_id or ""
    code = status.contract_status
    pending = payment.status == enums.PaymentStatus.PENDING
    if code in ACTIVATED_STATUSES:
        raw = {"completed_at": now.isoformat(), "nasiya_contract_id": txn}
        case = services.late_capture_case(order, payment, now)
        if case is None:
            services.mark_paid(order.pk, payment.id, PROVIDER, txn, now, raw=raw)
            return "paid"
        services.record_late_capture(order.pk, payment.id, PROVIDER, txn, case=case, at=now, raw=raw)
        return "late_capture"
    if code == protocol.CONTRACT_CANCELLED:
        payment_services.merge_provider_state(
            payment.id, {"contract_cancelled_at": now.isoformat(), "final_checked": True}
        )
        if pending:
            services.fail_payment_effects(
                order.pk, payment.id, "cancelled_by_provider", now, provider_txn_id=txn
            )
            return "failed"
        return "unchanged"
    if code == protocol.CONTRACT_MODERATION:
        return "unchanged"  # a person at Nasiya decides it: stay pending and in flight
    if code == protocol.CONTRACT_UNCONFIRMED:
        dead = not pending or order.status != enums.OrderStatus.AWAITING_PAYMENT
        if dead:
            # nobody can still pay this: the contract must not keep the customer's limit (never confirmed)
            return "unchanged" if payment.provider_state.get("contract_cancelled_at") else "cancel"
        if status.is_signed:
            return "confirm"
        deadline = _state_instant(payment.provider_state, "sign_deadline")
        return "cancel" if deadline is not None and now >= deadline else "unchanged"
    logger.warning("uzum_nasiya.unknown_status %s", {"payment_id": payment.id, "status": code})
    return "unchanged"


def _apply_paid(
    order: Order, payment: payment_selectors.PaymentRow, status: ContractStatus, now: datetime
) -> str:
    if status.contract_status != protocol.CONTRACT_CANCELLED:
        return "unchanged"
    open_refunds = list(
        Refund.objects.filter(payment_id=payment.id, state__in=OPEN_REFUND_STATES).order_by("id")
    )
    if not open_refunds:
        # the contract was cancelled at Nasiya and we did not ask for it: leave the state for staff
        _alert(
            "uzum_nasiya.cancelled_after_paid",
            {"payment_id": payment.id, "order_id": order.pk},
            str(payment.id),
        )
        return "reverted"
    closed = False
    for refund in open_refunds:
        if refund.state == enums.RefundState.SUBMITTING:
            _close_refund(order, refund.pk, payment.transaction_id or "", now)
            closed = True
    return "refunded" if closed else "unchanged"


def _close_refund(order: Order, refund_id: int, provider_refund_id: str, now: datetime) -> None:
    result = payment_services.mark_succeeded(
        refund_id, now, provider_refund_id=provider_refund_id, provider_state={"done": True}
    )
    services.record_refund_outcome(order, result, at=now)


def sync_payment(payment_id: int) -> str:
    """Read the payment's contract (no lock held), apply it, and do what the decision asks outside the Order
    lock (confirm a signed contract, cancel a dead one). A transport failure raises ``outbox.RetryLater``
    (the reconciler asks again); a read refused definitively is left alone."""
    payment = payment_selectors.get_payment(payment_id)
    if payment is None or payment.provider != PROVIDER or not payment.transaction_id:
        return "unchanged"
    if integration_modes.callbacks_refused(PROVIDER):
        return "unchanged"  # a fake under the production settings honours no capture
    try:
        contract_id = int(payment.transaction_id)
    except ValueError:
        return "unchanged"
    order = Order.objects.get(pk=payment.order_id)
    port = get_uzum_nasiya(services.fake_scenario(order, PROVIDER))
    try:
        status = port.contract_status(contract_id)
    except NasiyaUnavailable as exc:
        raise outbox.RetryLater(timedelta(seconds=30), "uzum nasiya status unavailable") from exc
    except NasiyaRejected as exc:
        logger.warning("uzum_nasiya.status_rejected %s", {"payment_id": payment.id, "code": exc.code})
        return "unchanged"
    outcome = apply_status(payment.id, status)
    if outcome == "confirm":
        return _confirm(payment.id, port, contract_id)
    if outcome == "cancel":
        return _cancel(payment.id, port, contract_id)
    return outcome


def _confirm(payment_id: int, port: UzumNasiya, contract_id: int) -> str:
    """``confirm`` a signed contract outside every lock. 0 and 4010 (already active) mean active; 4009 (not
    confirmable yet) is read again next round; a failure is repeated next round (``confirm`` is safe to
    repeat: the answer to a second one is 4010)."""
    try:
        port.confirm_contract(contract_id)
    except NasiyaRejected as exc:
        if exc.code != str(protocol.RC_ALREADY_ACTIVATED):
            logger.warning("uzum_nasiya.confirm_refused %s", {"payment_id": payment_id, "code": exc.code})
            return "unchanged"
    except NasiyaUnavailable as exc:
        logger.warning("uzum_nasiya.confirm_unavailable %s", {"payment_id": payment_id, "sent": exc.sent})
        raise outbox.RetryLater(timedelta(seconds=30), "uzum nasiya confirm unavailable") from exc
    return apply_status(payment_id, ContractStatus(contract_id, protocol.CONTRACT_ACTIVE, True))


def _cancel(payment_id: int, port: UzumNasiya, contract_id: int) -> str:
    """``cancel`` a contract nobody can pay any more, outside every lock; only an accepted cancel (or a
    contract Nasiya already shows cancelled) ends the payment — a failed one keeps it pending and is retried
    next round, because the contract might still be signed."""
    try:
        port.cancel_contract(contract_id)
    except NasiyaRejected as exc:
        # an incorrect status: it may have been signed or activated meanwhile; the next read decides
        logger.warning("uzum_nasiya.cancel_refused %s", {"payment_id": payment_id, "code": exc.code})
        return "unchanged"
    except NasiyaUnavailable as exc:
        logger.warning("uzum_nasiya.cancel_unavailable %s", {"payment_id": payment_id, "sent": exc.sent})
        raise outbox.RetryLater(timedelta(seconds=30), "uzum nasiya cancel unavailable") from exc
    return _finish_cancel(payment_id)


def _finish_cancel(payment_id: int) -> str:
    """The contract is cancelled at Nasiya: record it and end a still-pending payment (``sign_expired`` for an
    order that waits for payment, ``cancelled`` for one that was cancelled meanwhile)."""
    first = payment_selectors.get_payment(payment_id)
    if first is None:
        return "unchanged"
    with transaction.atomic():
        order = services.lock_order(first.order_id)
        instant = timeutils.now()
        payment = payment_selectors.get_payment(payment_id)
        assert payment is not None  # noqa: S101
        payment_services.merge_provider_state(
            payment.id,
            {
                "contract_cancelled_at": instant.isoformat(),
                "nasiya_status": protocol.CONTRACT_CANCELLED,
                "final_checked": True,
            },
        )
        if payment.status != enums.PaymentStatus.PENDING:
            return "unchanged"
        if order.status == enums.OrderStatus.AWAITING_PAYMENT:
            services.fail_payment_effects(
                order.pk, payment.id, "sign_expired", instant, provider_txn_id=payment.transaction_id
            )
        else:
            payment_services.fail_payment(payment.id, "cancelled", instant)
        return "failed"


def enqueue_sync(payment_id: int, key: str) -> None:
    outbox.enqueue(
        topics.UZUM_NASIYA_SYNC_CONTRACT,
        {"payment_id": payment_id},
        dedupe_key=topics.uzum_nasiya_sync_contract_key(payment_id, key),
    )


def poll_order(order: Order, now: datetime | None = None) -> bool:
    """The customer's order page asks for it: while a Nasiya payment with a contract is pending, enqueue a
    status sync (at most one per payment every :data:`POLL_BUCKET_SECONDS`) so the return page resolves
    without waiting for the beat. Returns whether a sync was enqueued."""
    instant = now or timeutils.now()
    if order.status != enums.OrderStatus.AWAITING_PAYMENT or integration_modes.callbacks_refused(PROVIDER):
        return False
    pending = payment_selectors.active_payment(order.pk, enums.PaymentStatus.PENDING)
    if pending is None or pending.provider != PROVIDER or not pending.transaction_id:
        return False
    bucket = int(instant.timestamp()) // POLL_BUCKET_SECONDS
    enqueue_sync(pending.id, f"poll:{bucket}")
    return True


# --- reconcile ----------------------------------------------------------------------------------------------


def reconcile(now: datetime | None = None) -> dict[str, int]:
    """The beat (``commerce.reconcile_uzum_nasiya``): sync pending Nasiya payments with a contract, those we
    failed within :data:`LATE_WINDOW` whose contract is not known to be cancelled, and the payments of
    ``submitting`` refunds; look again at refunds that were not finished. Counts only."""
    if integration_modes.callbacks_refused(PROVIDER):
        return {"payments": 0, "refunds": 0}
    instant = now or timeutils.now()
    with_contract = Payment.objects.filter(provider=PROVIDER).exclude(provider_txn_id="")
    payments = set(with_contract.filter(status=enums.PaymentStatus.PENDING).values_list("id", flat=True))
    payments |= {
        pk
        for pk, provider_state in with_contract.filter(
            status=enums.PaymentStatus.FAILED, failed_at__gte=instant - LATE_WINDOW
        ).values_list("id", "provider_state")
        if not (isinstance(provider_state, dict) and provider_state.get("final_checked"))
    }
    refunds = list(
        Refund.objects.filter(payment__provider=PROVIDER, state=enums.RefundState.SUBMITTING).values_list(
            "id", "payment_id", "last_attempt_at"
        )
    )
    payments |= {payment_id for _, payment_id, _ in refunds}
    for payment_id in sorted(payments):
        _run(lambda payment_id=payment_id: sync_payment(payment_id), f"payment {payment_id}")
    for refund_id, _, last_attempt in refunds:
        if last_attempt is None or last_attempt < instant - REFUND_RESEND_AFTER:
            refund = payment_selectors.get_refund(refund_id)
            if refund is not None and refund.state == enums.RefundState.SUBMITTING:
                _run(lambda refund=refund: submit_refund(refund), f"refund {refund_id}")
    return {"payments": len(payments), "refunds": len(refunds)}


def _run(step: Any, what: str) -> None:
    try:
        step()
    except outbox.RetryLater:
        logger.info("uzum_nasiya.reconcile: %s deferred (Nasiya unavailable)", what)
    except Exception:
        logger.exception("uzum_nasiya.reconcile: %s failed", what)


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
        logger.info("uzum_nasiya.refund: not claiming refund %s: %s", refund.id, exc)
        return None


def _succeed(refund_id: int, order_id: int, provider_refund_id: str) -> None:
    with transaction.atomic():
        order = services.lock_order(order_id)
        _close_refund(order, refund_id, provider_refund_id, timeutils.now())


def _unknown(refund_id: int, order_id: int, reason: str, attempts: int) -> None:
    result = payment_services.mark_unknown(refund_id, reason, timeutils.now(), expected_attempts=attempts)
    if result.changed:
        with transaction.atomic():
            order = services.lock_order(order_id)
            services.record_refund_outcome(order, result, at=timeutils.now())


def submit_refund(refund: payment_selectors.RefundRow) -> None:
    """The Nasiya branch of ``refund.submit`` (module docstring): ``cancel_contract``. The caller checked that
    the refund is ``requested`` / ``submitting`` and its payment ``paid``."""
    if integration_modes.callbacks_refused(PROVIDER):
        if refund.state == enums.RefundState.REQUESTED:
            payment_services.mark_manual_required(
                refund.id, timeutils.now(), reason=enums.RefundManualReason.UZUM_NASIYA_FAKE
            )
        else:
            _unknown(refund.id, refund.order_id, "uzum nasiya fake: refund outcome unknown", refund.attempts)
        return
    try:
        contract_id = int(refund.provider_payment_ref)
    except ValueError:
        _alert("uzum_nasiya.refund_no_contract", {"refund_id": refund.id}, str(refund.id))
        if refund.state == enums.RefundState.REQUESTED:
            payment_services.mark_manual_required(
                refund.id, timeutils.now(), reason=enums.RefundManualReason.UZUM_NASIYA_CANCEL_REFUSED
            )
        return
    order = Order.objects.get(pk=refund.order_id)
    port = get_uzum_nasiya(services.fake_scenario(order, PROVIDER))
    try:
        current = port.contract_status(contract_id)  # never cancelled blind
    except NasiyaUnavailable as exc:
        raise outbox.RetryLater(timedelta(seconds=30), "uzum nasiya status unavailable") from exc
    except NasiyaRejected as exc:
        claim = _claim(refund)
        if claim is not None:
            _refused(refund, exc, claim.attempts)
        return
    if current.contract_status == protocol.CONTRACT_CANCELLED:
        if refund.state == enums.RefundState.REQUESTED and _claim(refund) is None:
            return
        _succeed(refund.id, refund.order_id, str(contract_id))
        return
    claim = _claim(refund)
    if claim is None:
        return
    try:
        port.cancel_contract(contract_id)
    except NasiyaRejected as exc:
        _refused(refund, exc, claim.attempts)
        return
    except NasiyaUnavailable as exc:
        if not exc.sent:
            payment_services.release_claim(
                refund.id, str(exc), timeutils.now(), expected_attempts=claim.attempts
            )
            raise outbox.RetryLater(timedelta(seconds=30), "uzum nasiya cancel not processed") from exc
        # may have reached Nasiya: stays submitting; the reconciler reads the contract again (never blind)
        logger.warning("uzum_nasiya.refund_unavailable %s", {"refund_id": refund.id})
        payment_services.merge_refund_state(refund.id, {"sent_unknown_at": timeutils.now().isoformat()})
        return
    _succeed(refund.id, refund.order_id, str(contract_id))


def _refused(refund: payment_selectors.RefundRow, exc: NasiyaRejected, attempt: int) -> None:
    """Nasiya refused the cancel. A contract past what it cancels (4009 / 4005) or one it does not know (4004)
    is settled by staff in the Nasiya cabinet (``manual_required``); anything else fails the refund."""
    if exc.code in CANCEL_REFUSED_CODES:
        released = payment_services.release_claim(
            refund.id, f"nasiya {exc.code}", timeutils.now(), expected_attempts=attempt
        )
        if released.changed:
            payment_services.mark_manual_required(
                refund.id, timeutils.now(), reason=enums.RefundManualReason.UZUM_NASIYA_CANCEL_REFUSED
            )
        _alert(
            "uzum_nasiya.refund_cancel_refused",
            {"refund_id": refund.id, "payment_id": refund.payment_id, "code": exc.code},
            str(refund.id),
        )
        return
    with transaction.atomic():
        order = services.lock_order(refund.order_id)
        result = payment_services.mark_failed(
            refund.id, f"uzum_nasiya_{exc.code}"[:32], exc.message, timeutils.now(), expected_attempts=attempt
        )
        if result.changed:
            services.record_refund_outcome(order, result, at=timeutils.now())
    _alert("uzum_nasiya.refund_refused", {"refund_id": refund.id, "code": exc.code}, str(refund.id))


__all__ = [
    "ACTIVATED_STATUSES",
    "LATE_WINDOW",
    "CartItem",
    "CartLine",
    "CartNotRepresentable",
    "Eligibility",
    "TariffOffer",
    "apply_status",
    "build_cart",
    "build_lines",
    "contract_window_open",
    "eligibility",
    "enqueue_sync",
    "poll_order",
    "prepare_contract",
    "reconcile",
    "stored_link",
    "submit_refund",
    "sync_payment",
    "tariff_view",
    "tariffs",
]
