"""Alifpay in every provider-aware spot of commerce and payments (docs/integrations/alifpay.md): the state
rule (open / in flight / blocking), cancel, renew, refunds' manual reason and the provider lists. The pay
view, the webhook and the flow land with part 2; here nothing may raise for ``alifpay``."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from glowderma.accounts.models import Customer
from glowderma.commerce import selectors, services
from glowderma.commerce.models import Order
from glowderma.commerce.tests.support import place, seed_policies
from glowderma.commerce.tests.webhook_support import at, real_now
from glowderma.core import enums, integration_modes, labels
from glowderma.core.api.exceptions import PaymentInProgress
from glowderma.integrations.models import IntegrationState, WebhookInbox
from glowderma.payments import selectors as payment_selectors
from glowderma.payments import services as payment_services
from glowderma.payments.models import ALIFPAY_SETTLE_MARGIN, Payment, alifpay_invoice_over
from glowderma.payments.selectors import payment_rows
from glowderma.payments.tests.factories import PaymentFactory, RefundFactory

pytestmark = pytest.mark.django_db
ALIFPAY = enums.PaymentProvider.ALIFPAY
INVOICE_ID = "3f2b8c1e-6d4a-4b7e-9c11-0a1b2c3d4e5f"


@pytest.fixture
def now() -> datetime:
    seed_policies()
    return real_now()


def alifpay_order(customer: Customer, now: datetime, **kwargs: Any) -> Order:
    return place(customer, fulfilment="pickup", provider=ALIFPAY, when=now, **kwargs)


def state(created: datetime, *, seconds: int = 900) -> dict[str, Any]:
    return {
        "invoice_created_at": created.isoformat(),
        "invoice_expires_at": (created + timedelta(seconds=seconds)).isoformat(),
        "checkout_url": f"https://checkout.example.uz/?invoice={INVOICE_ID}",
        "ref": "r",
    }


def with_invoice(order: Order, created: datetime, **kwargs: Any) -> Payment:
    payment = Payment.objects.get(order=order, status="pending")
    payment.provider_txn_id = INVOICE_ID
    payment.provider_state = state(created, **kwargs)
    payment.save()
    return payment


# --- provider lists --------------------------------------------------------------------------------------


def test_every_payment_provider_is_in_every_provider_list() -> None:
    for provider in enums.PaymentProvider.values:
        assert provider in integration_modes.PAYMENT_PROVIDERS
        assert provider in integration_modes.PROVIDER_MODE_SETTINGS
        assert provider in integration_modes.CALLBACK_PROVIDERS
        assert provider in labels.PROVIDER
        assert provider in selectors.PROVIDER_BRANDS
        assert provider in WebhookInbox.Provider.values
        assert provider in IntegrationState.Provider.values
    assert integration_modes.PAYMENT_PROVIDERS[-1] == "alifpay"  # released clients pick the first


def test_the_alifpay_integration_state_row_exists() -> None:
    assert IntegrationState.objects.filter(provider="alifpay").exists()


def test_a_fake_alifpay_under_the_production_settings_takes_no_payment() -> None:
    with override_settings(DEV_FEATURES_ALLOWED=False, ALIFPAY_MODE="fake"):
        assert "alifpay" not in integration_modes.payable_providers()
        assert integration_modes.callbacks_refused("alifpay")
    assert "alifpay" in integration_modes.payable_providers()  # local / test settings


def test_the_sandbox_hosts_of_a_live_alifpay_are_listed() -> None:
    live = {"ALIFPAY_MODE": "live", "ALIFPAY_API_BASE_URL": "https://api.alifpay.uz/v2"}
    with override_settings(**live, ALIFPAY_CHECKOUT_BASE_URL="https://checkout.alifpay.uz"):
        assert "alifpay" not in integration_modes.sandbox_providers()
    with override_settings(**live, ALIFPAY_CHECKOUT_BASE_URL="https://checkout-dev.alifpay.uz"):
        assert "alifpay" in integration_modes.sandbox_providers()
    with override_settings(
        ALIFPAY_MODE="live",
        ALIFPAY_API_BASE_URL="https://api-sandbox.alifpay.uz/v2",
        ALIFPAY_CHECKOUT_BASE_URL="https://checkout.alifpay.uz",
    ):
        assert "alifpay" in integration_modes.sandbox_providers()
    with override_settings(ALIFPAY_MODE="fake", ALIFPAY_CHECKOUT_BASE_URL="https://checkout-dev.alifpay.uz"):
        assert "alifpay" not in integration_modes.sandbox_providers()


# --- the invoice window ----------------------------------------------------------------------------------


def test_an_invoice_is_over_only_a_margin_after_its_timeout() -> None:
    created = real_now()
    values = state(created, seconds=900)
    end = created + timedelta(seconds=900)
    assert not alifpay_invoice_over(values, created)
    assert not alifpay_invoice_over(values, end)
    assert not alifpay_invoice_over(values, end + ALIFPAY_SETTLE_MARGIN - timedelta(seconds=1))
    assert alifpay_invoice_over(values, end + ALIFPAY_SETTLE_MARGIN)


def test_a_payment_without_an_invoice_is_over_and_an_unreadable_end_never_is() -> None:
    assert alifpay_invoice_over({}, real_now())
    assert alifpay_invoice_over(None, real_now())
    assert alifpay_invoice_over({"invoice_expires_at": ""}, real_now())
    assert not alifpay_invoice_over({"invoice_expires_at": "tomorrow-ish"}, real_now())


def test_the_state_rule_follows_the_invoice(customer: Customer, now: datetime) -> None:
    order = alifpay_order(customer, now)
    payment = Payment.objects.get(order=order)
    assert selectors.attached_at(payment) is None  # no invoice yet: nothing attached
    assert not selectors.is_open(payment)
    assert not selectors.in_flight(payment, now)
    assert not selectors.blocks_other_providers(payment, now)
    assert selectors.alifpay_invoice_ends(payment) is None

    payment = with_invoice(order, now + timedelta(seconds=5))
    end = now + timedelta(seconds=905)
    assert selectors.attached_at(payment) == now + timedelta(seconds=5)
    assert selectors.alifpay_invoice_ends(payment) == end
    assert selectors.is_open(payment)
    for instant in (now + timedelta(seconds=60), end, end + ALIFPAY_SETTLE_MARGIN - timedelta(seconds=1)):
        assert selectors.in_flight(payment, instant)
        assert selectors.blocks_other_providers(payment, instant)
    after = end + ALIFPAY_SETTLE_MARGIN
    assert not selectors.in_flight(payment, after)
    assert not selectors.blocks_other_providers(payment, after)
    assert selectors.alifpay_invoice_ends(PaymentFactory.build(provider="click")) is None


def test_a_live_invoice_blocks_the_customer_deletion_and_the_cancel_action(
    customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    with_invoice(order, now + timedelta(seconds=5))
    with at(now + timedelta(seconds=30)):
        assert selectors.customer_inflight_order(customer.pk) == (order.pk, "alifpay")
        loaded = selectors.customer_order(order.pk, customer.pk)
        assert loaded is not None
        actions = selectors.actions(loaded, now + timedelta(seconds=30))
    assert actions["cancel"] is False
    assert selectors.provider_brand("alifpay") == "Alifpay"


def test_a_payment_attached_before_the_reservation_ended_keeps_its_grace(
    customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = with_invoice(order, now + timedelta(seconds=5))
    assert order.reservation_expires_at is not None
    just_after = order.reservation_expires_at + timedelta(seconds=30)
    assert selectors.is_payable(order, payment, just_after, attaching=False)
    assert not selectors.is_payable(order, payment, just_after, attaching=True)  # no new invoice in the grace
    assert order.pk in selectors.orders_in_payment_grace([order.pk], just_after)


# --- payments --------------------------------------------------------------------------------------------


def test_an_alifpay_payment_is_failable_only_when_its_invoice_is_over() -> None:
    created = real_now()
    values = state(created, seconds=900)
    end = created + timedelta(seconds=900)
    assert not payment_services.can_fail_unilaterally("alifpay", values, created)
    assert not payment_services.can_fail_unilaterally("alifpay", values, end)
    assert payment_services.can_fail_unilaterally("alifpay", values, end + ALIFPAY_SETTLE_MARGIN)
    assert payment_services.can_fail_unilaterally("alifpay", {}, created)  # no invoice was ever made


def test_a_live_invoice_is_never_failed_unilaterally(customer: Customer, now: datetime) -> None:
    order = alifpay_order(customer, now)
    payment = with_invoice(order, now + timedelta(seconds=5))
    result = payment_services.fail_payment(
        payment.pk, "abandoned", now + timedelta(seconds=30), unilateral=True
    )
    assert not result.changed
    payment.refresh_from_db()
    assert payment.status == "pending"
    result = payment_services.fail_payment(
        payment.pk, "abandoned", now + timedelta(minutes=30), unilateral=True
    )
    assert result.changed


# --- orders ----------------------------------------------------------------------------------------------


def test_an_order_can_be_placed_with_alifpay(customer: Customer, now: datetime) -> None:
    order = alifpay_order(customer, now)
    assert order.payment_provider == ALIFPAY
    payment = Payment.objects.get(order=order)
    assert payment.provider == ALIFPAY and payment.amount == order.total


def test_ensure_payable_payment_reuses_a_live_invoice_and_renews_a_spent_one(
    customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    first = with_invoice(order, now + timedelta(seconds=5))
    reused = services.ensure_payable_payment(order.pk, ALIFPAY, at=now + timedelta(seconds=60))
    assert reused.id == first.pk
    # a spent attempt is only replaced on request (renew), and never while the invoice may still be paid
    still_open = now + timedelta(seconds=300)
    assert services.ensure_payable_payment(order.pk, ALIFPAY, at=still_open).id == first.pk
    with pytest.raises(PaymentInProgress):
        services.ensure_payable_payment(order.pk, ALIFPAY, renew=True, at=still_open)
    over = now + timedelta(seconds=5 + 900) + ALIFPAY_SETTLE_MARGIN
    renewed = services.ensure_payable_payment(order.pk, ALIFPAY, renew=True, at=over)
    assert renewed.id != first.pk
    first.refresh_from_db()
    assert first.status == "failed" and first.error_code == "abandoned"
    assert Payment.objects.filter(order=order, status="pending").count() == 1


def test_another_provider_cannot_take_over_a_live_alifpay_invoice(customer: Customer, now: datetime) -> None:
    order = alifpay_order(customer, now)
    with_invoice(order, now + timedelta(seconds=5))
    with pytest.raises(PaymentInProgress):
        services.ensure_payable_payment(order.pk, enums.PaymentProvider.CLICK, at=now + timedelta(seconds=60))


def test_the_customer_cannot_cancel_while_the_invoice_is_live(customer: Customer, now: datetime) -> None:
    order = alifpay_order(customer, now)
    with_invoice(order, now + timedelta(seconds=5))
    with pytest.raises(PaymentInProgress):
        services.cancel_by_customer(order.pk, customer.pk, at=now + timedelta(seconds=60))
    spent = now + timedelta(seconds=5 + 900) + ALIFPAY_SETTLE_MARGIN
    services.cancel_by_customer(order.pk, customer.pk, at=spent)
    order.refresh_from_db()
    assert order.status == enums.OrderStatus.CANCELLED


# --- refunds ---------------------------------------------------------------------------------------------


def paid_alifpay_row() -> payment_selectors.PaymentRow:
    payment = PaymentFactory.create(provider=ALIFPAY, provider_txn_id=INVOICE_ID)
    row = payment_selectors.get_payment(payment.pk)
    assert row is not None
    return row


def test_a_refund_of_a_fake_alifpay_under_the_production_settings_is_manual() -> None:
    row = paid_alifpay_row()
    with override_settings(DEV_FEATURES_ALLOWED=False, ALIFPAY_MODE="fake"):
        assert services.refund_manual_reason(row) == enums.RefundManualReason.ALIFPAY_FAKE.value
    assert services.refund_manual_reason(row) is None  # fake under local/test: submitted like any other
    with override_settings(DEV_FEATURES_ALLOWED=False, ALIFPAY_MODE="live"):
        assert services.refund_manual_reason(row) is None


def test_refund_rows_name_the_invoice_and_the_manual_reason() -> None:
    payment = PaymentFactory.create(provider=ALIFPAY, provider_txn_id=INVOICE_ID)
    assert payment_rows.provider_payment_ref(payment) == INVOICE_ID
    refund = RefundFactory.create(payment=payment, manual_required=True, manual_reason="")
    assert payment_rows.refund_manual_reason_of(refund, payment) == "alifpay_fake"


# --- the pay view (part 2 fills it in) -------------------------------------------------------------------


def test_paying_with_alifpay_is_a_clean_503_until_the_flow_lands(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    with at(now + timedelta(seconds=5)):
        response = customer_client.post(
            f"/api/v1/orders/{order.pk}/pay/",
            {"provider": "alifpay"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        )
    assert response.status_code == 503
    assert response.json()["code"] == "provider_unavailable"
    assert Payment.objects.filter(order=order).count() == 1  # no second attempt was written
