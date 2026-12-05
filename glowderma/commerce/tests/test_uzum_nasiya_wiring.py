"""Uzum Nasiya in the provider-aware spots that exist before its flow (part 2): the provider lists, the
fake-in-production rule, the sandbox warning, the fake-scenario header and the two views that must not fall
through to another provider's path for ``uzum_nasiya``."""

from __future__ import annotations

import importlib
import uuid
from collections.abc import Iterator
from datetime import datetime

import pytest
from django.test import override_settings
from django.urls import clear_url_caches
from rest_framework.test import APIClient

from glowderma.accounts.models import Customer
from glowderma.commerce import selectors, services
from glowderma.commerce.tests.support import place, seed_policies
from glowderma.commerce.tests.webhook_support import real_now
from glowderma.core import enums, integration_modes, labels, timeutils
from glowderma.integrations.models import IntegrationState
from glowderma.payments import services as payment_services
from glowderma.payments.models import Payment

pytestmark = pytest.mark.django_db
NASIYA = enums.PaymentProvider.UZUM_NASIYA


@pytest.fixture
def dev_routes() -> Iterator[None]:
    import config.urls

    with override_settings(FAKE_PAYMENTS_ENABLED=True):
        importlib.reload(config.urls)
        clear_url_caches()
        yield
    importlib.reload(config.urls)
    clear_url_caches()


def test_uzum_nasiya_is_in_the_provider_lists_after_alifpay() -> None:
    assert NASIYA.value == "uzum_nasiya"
    assert integration_modes.PROVIDER_MODE_SETTINGS["uzum_nasiya"] == "UZUM_NASIYA_MODE"
    assert integration_modes.PAYMENT_PROVIDERS[-1] == "uzum_nasiya"  # released clients pick the first
    assert "uzum_nasiya" in integration_modes.CALLBACK_PROVIDERS
    assert labels.PROVIDER[NASIYA] == "Uzum Nasiya"
    assert selectors.PROVIDER_BRANDS[NASIYA] == "Uzum Nasiya"
    assert IntegrationState.objects.filter(provider="uzum_nasiya").exists()


def test_a_fake_nasiya_under_the_production_settings_is_not_offered() -> None:
    with override_settings(DEV_FEATURES_ALLOWED=False, UZUM_NASIYA_MODE="fake"):
        assert "uzum_nasiya" not in integration_modes.payable_providers()
        assert integration_modes.callbacks_refused("uzum_nasiya")
    with override_settings(DEV_FEATURES_ALLOWED=False, UZUM_NASIYA_MODE="live"):
        assert "uzum_nasiya" in integration_modes.payable_providers()
    assert "uzum_nasiya" in integration_modes.payable_providers()  # local / test settings


def test_the_sandbox_markers_of_a_live_nasiya_base_url_are_listed() -> None:
    live = {"UZUM_NASIYA_MODE": "live"}
    with override_settings(**live, UZUM_NASIYA_BASE_URL="https://merchants-api.uzumnasiya.uz"):
        assert "uzum_nasiya" not in integration_modes.sandbox_providers()
    with override_settings(**live, UZUM_NASIYA_BASE_URL="https://merchants-api-test.uzumnasiya.uz"):
        assert "uzum_nasiya" in integration_modes.sandbox_providers()
    with override_settings(UZUM_NASIYA_MODE="fake", UZUM_NASIYA_BASE_URL="https://sandbox.uzumnasiya.uz"):
        assert "uzum_nasiya" not in integration_modes.sandbox_providers()


def test_pay_with_nasiya_is_unavailable_until_its_flow_lands(
    customer_client: APIClient, customer: Customer
) -> None:
    """Part 2 replaces the guard; until then no payment row is added and no other provider's path runs."""
    seed_policies()
    order = place(customer, fulfilment="pickup", provider="uzum_nasiya", when=timeutils.now())
    answer = customer_client.post(
        f"/api/v1/orders/{order.pk}/pay/",
        {"provider": "uzum_nasiya"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert answer.status_code == 503 and answer.json()["code"] == "provider_unavailable"
    assert Payment.objects.filter(order=order).count() == 1  # the pending row placing made; nothing new


def test_simulate_nasiya_never_falls_through_to_another_provider(
    dev_routes: None, customer_client: APIClient, customer: Customer
) -> None:
    seed_policies()
    order = place(customer, fulfilment="pickup", provider="uzum_nasiya")
    response = customer_client.post(
        f"/api/v1/dev/payments/{order.pk}/simulate/",
        {"outcome": "success", "provider": "uzum_nasiya"},
        format="json",
    )
    assert response.status_code == 200, response.json()
    assert response.json()["provider"] == "uzum_nasiya"
    assert [step["call"] for step in response.json()["steps"]] == ["simulate"]
    assert "uzum_nasiya" in response.json()["steps"][0]["response"]["error"]


def test_a_pending_nasiya_payment_is_inert_until_its_flow_lands(customer: Customer) -> None:
    """The placed order holds a pending Nasiya payment: no state rule raises for it, it is never open or in
    flight, and the customer can cancel the order."""
    seed_policies()
    now: datetime = real_now()
    order = place(customer, fulfilment="pickup", provider="uzum_nasiya", when=now)
    payment = Payment.objects.get(order=order, status="pending")
    assert selectors.attached_at(payment) is None and not selectors.is_open(payment)
    assert selectors.inflight_payment(order.pk, now) is None
    assert payment_services.can_fail_unilaterally("uzum_nasiya", {}) is True
    services.cancel_by_customer(order.pk, customer.pk, at=now)
    payment.refresh_from_db()
    assert payment.status == "failed"
