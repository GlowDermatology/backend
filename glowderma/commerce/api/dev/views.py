"""``POST dev/payments/{order_id}/simulate/`` (customer contract §2.15; local/test settings only).

Mounted by ``config.urls`` only with ``DEV_FEATURES_ALLOWED``, ``FAKE_PAYMENTS_ENABLED`` and fake Click/Payme.
It builds a correctly signed Click Prepare + Complete (or Payme ``CheckPerformTransaction`` +
``CreateTransaction`` + ``PerformTransaction`` / ``CancelTransaction``, the Uzum payer on the fake form and
Uzum's callback, or the Alifpay payer on the fake invoice and Alifpay's signed webhook) and runs it through
the **real webhook views** in-process, so the mobile team can finish a
purchase without provider accounts."""

from __future__ import annotations

import json
import uuid
from typing import Any, cast
from urllib.parse import urlencode

from django.conf import settings
from django.test import RequestFactory
from rest_framework.exceptions import NotFound
from rest_framework.request import Request
from rest_framework.response import Response

from glowderma.accounts.api.customer_base import CustomerAPIView
from glowderma.accounts.models import Customer
from glowderma.commerce import alifpay_flow, payment_ref, selectors, services, uzum_flow, uzum_nasiya_flow
from glowderma.commerce.api.dev.schemas.payments import SIMULATE_PAYMENT_POST
from glowderma.commerce.api.dev.serializers import (
    SimulateResultSerializer,
    SimulateSerializer,
)
from glowderma.commerce.api.webhooks.alifpay import AlifpayWebhookView
from glowderma.commerce.api.webhooks.click import ClickCompleteView, ClickPrepareView
from glowderma.commerce.api.webhooks.payme import PaymeView, now_ms
from glowderma.commerce.api.webhooks.uzum import UzumWebhookView
from glowderma.commerce.models import Order
from glowderma.core import enums
from glowderma.integrations.alifpay import fake as fake_alifpay
from glowderma.integrations.alifpay import protocol as alifpay_protocol
from glowderma.integrations.alifpay import sandbox as alifpay_sandbox
from glowderma.integrations.click import fake as fake_click
from glowderma.integrations.click import sandbox as click_sandbox
from glowderma.integrations.payme import fake as fake_payme
from glowderma.integrations.payme import sandbox as payme_sandbox
from glowderma.integrations.uzum import fake as fake_uzum
from glowderma.integrations.uzum import sandbox as uzum_sandbox
from glowderma.integrations.uzum_nasiya import fake as fake_nasiya
from glowderma.integrations.uzum_nasiya import protocol as nasiya_protocol
from glowderma.payments import selectors as payment_selectors

CLICK_DECLINED = -5017
PAYME_REASON_EXECUTION_ERROR = 3


def _digits(value: str) -> str:
    return "".join(ch for ch in value if ch.isdigit()) or "1"


def _attempt(order: Order) -> int:
    """How many provider transactions the order has seen: the first run keeps the design's ids, every later
    run (a "payment failed, pay again" retry) gets fresh ones, because a provider transaction id is never
    reused (a closed one answers Click ``-9`` / Payme ``-31008``)."""
    return order.payments.exclude(provider_txn_id="").count()


def _fresh_id(base: str, attempt: int, *, pinned: bool, separator: str = "") -> str:
    """``base`` on the first attempt or when the scenario pins the id; else ``base`` + a fixed-width attempt
    suffix (fixed width keeps ids of different orders apart)."""
    return base if pinned or attempt == 0 else f"{base}{separator}{attempt:03d}"


def _click(order: Order, success: bool) -> list[dict[str, Any]]:
    scenario = services.fake_scenario(order, "click")
    attempt = _attempt(order)
    txn = _fresh_id(
        _digits(fake_click.transaction_id(order.pk, scenario)),
        attempt,
        pinned=bool(scenario.get("transaction_id")),
    )
    paydoc = _fresh_id(
        _digits(fake_click.paydoc_id(order.pk, scenario)), attempt, pinned=bool(scenario.get("paydoc_id"))
    )
    reference = payment_ref.build(order.pk)
    factory = RequestFactory()
    steps: list[dict[str, Any]] = []
    prepare = click_sandbox.prepare_params(
        click_trans_id=txn, merchant_trans_id=reference, amount=order.total, click_paydoc_id=paydoc
    )
    answer = _call(
        ClickPrepareView,
        factory.post(
            "/api/v1/webhooks/click/prepare/",
            urlencode(prepare),
            content_type="application/x-www-form-urlencoded",
        ),
    )
    steps.append({"call": "prepare", "response": answer})
    if answer.get("error") != 0:
        return steps
    complete = click_sandbox.complete_params(
        click_trans_id=txn,
        merchant_trans_id=reference,
        merchant_prepare_id=answer["merchant_prepare_id"],
        amount=order.total,
        click_paydoc_id=paydoc,
        error=0 if success else CLICK_DECLINED,
    )
    answer = _call(
        ClickCompleteView,
        factory.post(
            "/api/v1/webhooks/click/complete/",
            urlencode(complete),
            content_type="application/x-www-form-urlencoded",
        ),
    )
    steps.append({"call": "complete", "response": answer})
    return steps


def _payme(order: Order, success: bool) -> list[dict[str, Any]]:
    scenario = services.fake_scenario(order, "payme")
    txn = _fresh_id(
        fake_payme.transaction_id(order.pk, scenario),
        _attempt(order),
        pinned=bool(scenario.get("transaction_id")),
        separator="-",
    )
    reference = payment_ref.build(order.pk)
    tiyin = order.total * 100
    factory = RequestFactory()
    auth = payme_sandbox.auth_header()
    steps: list[dict[str, Any]] = []
    calls = [
        ("check_perform", payme_sandbox.check_perform(reference, tiyin)),
        ("create", payme_sandbox.create(txn, reference, tiyin, now_ms())),
        ("perform", payme_sandbox.perform(txn))
        if success
        else ("cancel", payme_sandbox.cancel(txn, PAYME_REASON_EXECUTION_ERROR)),
    ]
    for name, body in calls:
        request = factory.post(
            "/api/v1/webhooks/payme/",
            json.dumps(body),
            content_type="application/json",
            HTTP_AUTHORIZATION=auth,
        )
        answer = _call(PaymeView, request)
        steps.append({"call": name, "response": answer})
        if "error" in answer:
            break
    return steps


def _uzum(order: Order, success: bool) -> list[dict[str, Any]]:
    """The payer on the fake Uzum form: the order's registered pending Uzum payment (``pay/`` first) is
    completed or declined at the fake, Uzum's callback is posted through the real view, and the status sync
    it enqueues runs inline."""
    payment = payment_selectors.active_payment(order.pk, enums.PaymentStatus.PENDING)
    if payment is None or payment.provider != enums.PaymentProvider.UZUM or not payment.transaction_id:
        return [{"call": "register", "response": {"error": "no registered Uzum payment: call pay/ first"}}]
    order_id = payment.transaction_id
    if success:
        fake_uzum.complete(order_id)
    else:
        fake_uzum.decline(order_id)
    body = uzum_sandbox.callback(
        order_id=order_id,
        order_number=str(payment.provider_state.get("order_number", "")),
        operation_type="COMPLETE" if success else "AUTHORIZE",
        operation_state="SUCCESS" if success else "FAIL",
    )
    request = RequestFactory().post(
        f"/api/v1/webhooks/uzum/?{urlencode({'token': settings.UZUM_CALLBACK_TOKEN})}",
        json.dumps(body),
        content_type="application/json",
    )
    steps = [{"call": "callback", "response": _call(UzumWebhookView, request)}]
    steps.append({"call": "sync", "response": {"outcome": uzum_flow.sync_payment(payment.id)}})
    return steps


def _alifpay(order: Order, success: bool) -> list[dict[str, Any]]:
    """The payer on the fake Alifpay checkout: the order's pending Alifpay payment (``pay/`` first) is paid,
    or one attempt of it declined (the invoice stays payable, as at Alifpay), at the fake; Alifpay's signed
    webhook is posted through the real view and the status sync it enqueues runs inline."""
    payment = payment_selectors.active_payment(order.pk, enums.PaymentStatus.PENDING)
    if payment is None or payment.provider != enums.PaymentProvider.ALIFPAY or not payment.transaction_id:
        return [{"call": "invoice", "response": {"error": "no Alifpay invoice: call pay/ first"}}]
    invoice_id = payment.transaction_id
    if success:
        fake_alifpay.pay(invoice_id)
        status = alifpay_protocol.SUCCEEDED
    else:
        fake_alifpay.fail(invoice_id)
        status = alifpay_protocol.DECLINED
    body = alifpay_sandbox.invoice_body(
        invoice_id=invoice_id,
        price=alifpay_protocol.to_tiyin(payment.amount),
        payment_id=str(uuid.uuid4()),
        status=status,
    )
    raw, headers = alifpay_sandbox.signed(body, str(settings.ALIFPAY_WEBHOOK_SECRET))
    request = RequestFactory().post(
        f"/api/v1/webhooks/alifpay/?{urlencode({'ref': payment_ref.build(order.pk)})}",
        raw,
        content_type="application/json",
        HTTP_SIGNATURE=headers[alifpay_protocol.SIGNATURE_HEADER],
    )
    steps = [{"call": "webhook", "response": _call(AlifpayWebhookView, request)}]
    steps.append({"call": "sync", "response": {"outcome": alifpay_flow.sync_payment(payment.id)}})
    return steps


def _nasiya(order: Order, success: bool) -> list[dict[str, Any]]:
    """The customer in the fake Uzum Nasiya WebView: the order's pending Nasiya contract (``pay/`` first) is
    signed (``success``: the status sync then confirms it and the payment is paid) or cancelled at Nasiya
    (the sync fails the payment). Nasiya never calls us, so the sync runs inline."""
    payment = payment_selectors.active_payment(order.pk, enums.PaymentStatus.PENDING)
    if payment is None or payment.provider != enums.PaymentProvider.UZUM_NASIYA or not payment.transaction_id:
        return [{"call": "contract", "response": {"error": "no Uzum Nasiya contract: call pay/ first"}}]
    contract_id = int(payment.transaction_id)
    if success:
        fake_nasiya.sign(contract_id)
        step = "sign"
    else:
        fake_nasiya.set_status(contract_id, nasiya_protocol.CONTRACT_CANCELLED)
        step = "cancel"
    return [
        {"call": step, "response": {"contract_id": contract_id}},
        {"call": "sync", "response": {"outcome": uzum_nasiya_flow.sync_payment(payment.id)}},
    ]


def _call(view: Any, request: Any) -> dict[str, Any]:
    response = view.as_view()(request)
    return cast(dict[str, Any], response.data)


class SimulatePaymentView(CustomerAPIView):
    @SIMULATE_PAYMENT_POST
    def post(self, request: Request, order_id: int) -> Response:
        customer = cast(Customer, request.user)
        order = selectors.customer_order(order_id, customer.pk)
        if order is None:
            raise NotFound
        body = SimulateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        provider = body.validated_data["provider"] or order.payment_provider
        success = body.validated_data["outcome"] == "success"
        if provider == enums.PaymentProvider.CLICK:
            steps = _click(order, success)
        elif provider == enums.PaymentProvider.PAYME:
            steps = _payme(order, success)
        elif provider == enums.PaymentProvider.UZUM:
            steps = _uzum(order, success)
        elif provider == enums.PaymentProvider.ALIFPAY:
            steps = _alifpay(order, success)
        elif provider == enums.PaymentProvider.UZUM_NASIYA:
            steps = _nasiya(order, success)
        else:
            raise ValueError(f"Unknown payment provider {provider!r}")
        return Response(
            SimulateResultSerializer({"order_id": order.pk, "provider": provider, "steps": steps}).data
        )
