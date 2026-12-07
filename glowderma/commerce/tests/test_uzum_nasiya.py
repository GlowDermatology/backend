"""Uzum Nasiya end to end over the fake (docs/integrations/uzum-nasiya.md): eligibility, tariffs, pay (a
contract the customer signs in Nasiya's WebView), the status sync (confirm / cancel / moderation), the state
rule against cancel / expiry / other providers, late activations, refunds (the cancel of the contract),
reconcile and the dev simulator."""

from __future__ import annotations

import importlib
import threading
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from django.conf import settings
from django.test import override_settings
from django.urls import clear_url_caches
from rest_framework.test import APIClient

from glowderma.accounts.models import Customer
from glowderma.commerce import selectors, services, tasks, uzum_nasiya_flow
from glowderma.commerce.models import Order, OrderEvent
from glowderma.commerce.tests.support import admin, credit, place, product, seed_policies
from glowderma.commerce.tests.webhook_support import at, real_now
from glowderma.core import alerts, enums, integration_modes, outbox, timeutils
from glowderma.core.api.exceptions import PaymentInProgress
from glowderma.core.models import OutboxMessage
from glowderma.integrations.uzum_nasiya import fake as fake_nasiya
from glowderma.integrations.uzum_nasiya import protocol
from glowderma.integrations.uzum_nasiya.ports import ContractStatus, NasiyaUnexpectedAnswer
from glowderma.payments import services as payment_services
from glowderma.payments.models import NASIYA_SETTLE_MARGIN, Payment, Refund, nasiya_contract_over

pytestmark = pytest.mark.django_db
NASIYA = enums.PaymentProvider.UZUM_NASIYA
SYNC_TOPIC = "uzum_nasiya.sync_contract"


@pytest.fixture
def now() -> datetime:
    seed_policies()
    return real_now()


@pytest.fixture
def raised(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any], str]]:
    """Every alert raised through ``core.alerts`` while the test runs: ``(event, fields, scope)``."""
    found: list[tuple[str, dict[str, Any], str]] = []

    def record(event: str, fields: Any = None, *, scope: str = "") -> bool:
        found.append((event, dict(fields or {}), scope))
        return True

    monkeypatch.setattr(alerts, "alert", record)
    return found


@pytest.fixture
def dev_routes() -> Iterator[None]:
    import config.urls

    with override_settings(FAKE_PAYMENTS_ENABLED=True):
        importlib.reload(config.urls)
        clear_url_caches()
        yield
    importlib.reload(config.urls)
    clear_url_caches()


def pay(client: APIClient, order: Order, tariff: str | None = "3 Default", **extra: Any) -> Any:
    body: dict[str, Any] = {"provider": "uzum_nasiya"}
    if tariff is not None:
        body["tariff"] = tariff
    return client.post(
        f"/api/v1/orders/{order.pk}/pay/",
        body,
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        **extra,
    )


def nasiya_order(customer: Customer, now: datetime, **kwargs: Any) -> Order:
    return place(customer, fulfilment="pickup", provider=NASIYA, when=now, **kwargs)


def expires(order: Order) -> datetime:
    assert order.reservation_expires_at is not None
    return order.reservation_expires_at


def contracted(client: APIClient, order: Order, when: datetime, tariff: str = "3 Default") -> Payment:
    with at(when):
        answer = pay(client, order, tariff)
    assert answer.status_code == 200, answer.json()
    payment = Payment.objects.get(pk=answer.json()["payment_id"])
    assert payment.provider_txn_id, answer.json()
    return payment


def deadline(payment: Payment) -> datetime:
    payment.refresh_from_db()
    return datetime.fromisoformat(payment.provider_state["sign_deadline"])


def contract_id(payment: Payment) -> int:
    return int(payment.provider_txn_id)


def remote_status(payment: Payment) -> ContractStatus:
    return fake_nasiya.FakeUzumNasiya().contract_status(contract_id(payment))


def call_count(method: str) -> int:
    return [name for name, _ in fake_nasiya.calls].count(method)


def sync_messages() -> int:
    count = 0
    for message in OutboxMessage.objects.filter(topic=SYNC_TOPIC, status="pending").order_by("id"):
        tasks.sync_uzum_nasiya_contract(message)
        OutboxMessage.objects.filter(pk=message.pk).update(status="done")
        count += 1
    return count


def run_refunds(order: Order) -> None:
    for message in OutboxMessage.objects.filter(
        topic="refund.submit", status="pending", payload__order_id=order.pk
    ).order_by("id"):
        tasks.handle_refund_submit(message)
        OutboxMessage.objects.filter(pk=message.pk).update(status="done")


def clear_scenario(order: Order) -> None:
    Order.objects.filter(pk=order.pk).update(metadata={})


def paid_order(client: APIClient, customer: Customer, now: datetime, **kwargs: Any) -> tuple[Order, Payment]:
    order = nasiya_order(customer, now, **kwargs)
    payment = contracted(client, order, now + timedelta(seconds=5))
    fake_nasiya.sign(contract_id(payment))
    with at(now + timedelta(seconds=60)):
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "paid"
    order.refresh_from_db()
    return order, payment


# --- eligibility -----------------------------------------------------------------------------------------


def test_eligibility_of_a_verified_buyer(customer_client: APIClient, customer: Customer) -> None:
    answer = customer_client.get("/api/v1/me/uzum-nasiya/eligibility/")
    assert answer.status_code == 200, answer.json()
    body = answer.json()
    assert body["category"] == "verified" and body["status"] == 4 and body["can_buy"] is True
    assert body["balance"] == fake_nasiya.DEFAULT_BALANCE and body["registration_url"] is None


@pytest.mark.parametrize(
    ("status", "category", "registration"),
    [
        (1, "needs_registration", True),
        (0, "needs_registration", True),
        (9, "refused", False),
        (403, "refused", False),
    ],
)
def test_eligibility_of_the_other_categories(
    customer: Customer, status: int, category: str, registration: bool
) -> None:
    result = uzum_nasiya_flow.eligibility(customer, scenario={"buyer": status})
    assert result.category == category and result.status == status and result.can_buy is False
    assert (result.registration_url is not None) is registration  # only a registration WebView is handed out
    if registration:
        assert result.registration_url and result.registration_url.startswith("https://")


def test_eligibility_uses_the_customers_own_phone(
    customer: Customer, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []
    original = fake_nasiya.FakeUzumNasiya.check_buyer

    def spy(self: fake_nasiya.FakeUzumNasiya, phone: str) -> Any:
        seen.append(phone)
        return original(self, phone)

    monkeypatch.setattr(fake_nasiya.FakeUzumNasiya, "check_buyer", spy)
    uzum_nasiya_flow.eligibility(customer)
    assert seen == [customer.phone]


def test_eligibility_needs_a_phone(customer_client: APIClient, customer: Customer) -> None:
    Customer.objects.filter(pk=customer.pk).update(phone=None)
    answer = customer_client.get("/api/v1/me/uzum-nasiya/eligibility/")
    assert answer.status_code == 409 and answer.json()["code"] == "phone_required"
    assert fake_nasiya.calls == []


@pytest.mark.parametrize("outcome", ["down", "unknown"])
def test_eligibility_answers_503_when_nasiya_does_not(customer: Customer, outcome: str) -> None:
    from glowderma.core.api.exceptions import ProviderUnavailable

    with pytest.raises(ProviderUnavailable):
        uzum_nasiya_flow.eligibility(customer, scenario={"buyer": outcome})


# --- tariffs ---------------------------------------------------------------------------------------------


def tariffs(client: APIClient, order: Order, **extra: Any) -> Any:
    return client.post(f"/api/v1/orders/{order.pk}/uzum-nasiya/tariffs/", format="json", **extra)


def test_tariffs_list_every_plan_with_the_reason_a_plan_is_unavailable(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    answer = tariffs(customer_client, order)
    assert answer.status_code == 200, answer.json()
    body = answer.json()
    assert body["order_id"] == order.pk and body["amount"] == order.total
    by_id = {row["tariff"]: row for row in body["tariffs"]}
    assert set(by_id) == {"3 Default", "6 Default", "12 Default"}
    assert by_id["3 Default"]["available"] is True and by_id["3 Default"]["error_message"] == ""
    assert by_id["3 Default"]["total"] > order.total and by_id["3 Default"]["month"] > 0
    assert by_id["12 Default"]["available"] is False and by_id["12 Default"]["error_message"]
    assert [name for name, _ in fake_nasiya.calls] == ["check_buyer", "calculate"]


def test_a_plan_beyond_the_limit_is_listed_unavailable(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now, fake={"uzum_nasiya": {"balance": 100_000}})
    plans = {row["tariff"]: row for row in tariffs(customer_client, order).json()["tariffs"]}
    assert plans["3 Default"]["available"] is False and plans["3 Default"]["error_message"]


def test_tariffs_of_an_unregistered_buyer_say_to_register_first(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now, fake={"uzum_nasiya": {"buyer": 1}})
    answer = tariffs(customer_client, order)
    assert answer.status_code == 409 and answer.json()["code"] == "nasiya_registration_required"
    assert answer.json()["details"]["registration_url"].startswith("https://")
    assert "calculate" not in [name for name, _ in fake_nasiya.calls]


def test_tariffs_of_a_refused_buyer(customer_client: APIClient, customer: Customer, now: datetime) -> None:
    order = nasiya_order(customer, now, fake={"uzum_nasiya": {"buyer": 9}})
    answer = tariffs(customer_client, order)
    assert answer.status_code == 409 and answer.json()["code"] == "nasiya_refused"
    assert answer.json()["details"] == {"status": 9}


def test_tariffs_when_nasiya_is_down_and_for_other_orders(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    down = nasiya_order(customer, now, fake={"uzum_nasiya": {"tariffs": "down"}})
    answer = tariffs(customer_client, down)
    assert answer.status_code == 503 and answer.json()["code"] == "provider_unavailable"
    stranger = place(provider=NASIYA, fulfilment="pickup", when=now)
    assert tariffs(customer_client, stranger).status_code == 404


def test_tariffs_of_a_cancelled_or_expired_order_are_refused(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    with at(expires(order) + timedelta(minutes=1)):
        assert tariffs(customer_client, order).json()["code"] == "order_expired"
    services.cancel_by_customer(order.pk, customer.pk, at=now + timedelta(seconds=5))
    assert tariffs(customer_client, order).json()["code"] == "not_payable"


# --- pay -------------------------------------------------------------------------------------------------


def test_pay_creates_one_contract_and_hands_out_its_signing_link(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    with at(now + timedelta(seconds=10)):
        answer = pay(customer_client, order)
    assert answer.status_code == 200, answer.json()
    body = answer.json()
    payment = Payment.objects.get(pk=body["payment_id"])
    assert body["provider"] == "uzum_nasiya" and body["app_url"] is None
    assert body["web_url"] == payment.provider_state["webview_path"]
    assert body["web_url"].startswith("https://nasiya.test/sign/")
    assert body["amount"] == order.total == payment.amount  # never the markup total
    state = payment.provider_state
    assert set(state) >= {
        "tariff",
        "period_months",
        "month",
        "total_with_markup",
        "deposit",
        "first_payment_date",
        "contract_created_at",
        "sign_deadline",
        "webview_path",
        "ext_order_id",
    }
    assert state["tariff"] == "3 Default" and state["period_months"] == 3
    assert int(state["total_with_markup"].split(".")[0]) > order.total
    created = datetime.fromisoformat(state["contract_created_at"])
    assert datetime.fromisoformat(state["sign_deadline"]) == created + timedelta(
        seconds=settings.UZUM_NASIYA_SIGN_TIMEOUT_SECS
    )
    # the earlier of the signing deadline and the reservation end
    assert datetime.fromisoformat(body["pay_by"]) == min(
        datetime.fromisoformat(state["sign_deadline"]), expires(order)
    )
    assert state["ext_order_id"].startswith(f"{settings.UZUM_NASIYA_ORDER_PREFIX}-{payment.pk}-")
    assert selectors.attached_at(payment) == created and selectors.is_open(payment)
    assert [name for name, _ in fake_nasiya.calls].count("create_contract") == 1


def test_the_contract_is_made_for_the_cart_lines_the_customer_pays(
    customer_client: APIClient, customer: Customer, now: datetime, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: dict[str, Any] = {}
    original = fake_nasiya.FakeUzumNasiya.create_contract

    def spy(self: fake_nasiya.FakeUzumNasiya, **kwargs: Any) -> Any:
        sent.update(kwargs)
        return original(self, **kwargs)

    monkeypatch.setattr(fake_nasiya.FakeUzumNasiya, "create_contract", spy)
    credit(customer, 40_000, now - timedelta(days=1))
    order = place(
        customer,
        [(product(90_000), 2), (product(40_000), 1)],
        fulfilment="delivery",
        provider=NASIYA,
        cashback=10_000,
        when=now,
    )
    contracted(customer_client, order, now + timedelta(seconds=10))
    lines = sent["lines"]
    assert sum(line.price * line.amount for line in lines) == order.total
    assert any(line.name == uzum_nasiya_flow.DELIVERY_LINE_NAME for line in lines)
    assert sent["callback_url"].startswith("https://")
    assert sent["tariff"] == "3 Default"


def test_a_second_tap_with_the_same_tariff_returns_the_stored_link(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    first = contracted(customer_client, order, now + timedelta(seconds=10))
    with at(now + timedelta(seconds=40)):
        second = pay(customer_client, order).json()
    assert second["payment_id"] == first.pk and second["web_url"] == first.provider_state["webview_path"]
    assert call_count("create_contract") == 1 and call_count("check_buyer") == 1  # nothing asked again


def test_another_tariff_cancels_the_unsigned_contract_and_creates_a_new_one(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    first = contracted(customer_client, order, now + timedelta(seconds=10))
    second = contracted(customer_client, order, now + timedelta(seconds=40), tariff="6 Default")
    first.refresh_from_db()
    assert second.pk != first.pk and first.status == "failed" and first.error_code == "superseded"
    assert first.provider_state["contract_cancelled_at"]
    assert remote_status(first).contract_status == protocol.CONTRACT_CANCELLED
    assert second.status == "pending" and second.provider_state["tariff"] == "6 Default"
    assert call_count("cancel_contract") == 1 and call_count("create_contract") == 2
    assert Payment.objects.filter(order=order, status="pending").count() == 1


def test_a_signed_contract_blocks_a_tariff_switch(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    first = contracted(customer_client, order, now + timedelta(seconds=10))
    fake_nasiya.sign(contract_id(first))
    with at(now + timedelta(seconds=40)):
        answer = pay(customer_client, order, "6 Default")
    assert answer.status_code == 409 and answer.json()["code"] == "payment_in_progress"
    assert answer.json()["details"] == {"provider": "uzum_nasiya", "order_id": order.pk}
    assert call_count("cancel_contract") == 0 and call_count("create_contract") == 1
    first.refresh_from_db()
    assert first.status == "pending"


def test_a_contract_in_moderation_is_never_replaced(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    first = contracted(customer_client, order, now + timedelta(seconds=10))
    fake_nasiya.set_status(contract_id(first), protocol.CONTRACT_MODERATION)
    with at(now + timedelta(seconds=40)):
        answer = pay(customer_client, order, "6 Default")
    assert answer.status_code == 409 and answer.json()["code"] == "payment_in_progress"
    assert call_count("cancel_contract") == 0


def test_a_spent_window_is_replaced_by_a_new_contract(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    first = contracted(customer_client, order, now + timedelta(seconds=5))
    over = deadline(first) + timedelta(seconds=30)
    Order.objects.filter(pk=order.pk).update(reservation_expires_at=over + timedelta(hours=1))
    second = contracted(customer_client, order, over)
    first.refresh_from_db()
    assert second.pk != first.pk and first.status == "failed" and first.error_code == "superseded"
    assert remote_status(first).contract_status == protocol.CONTRACT_CANCELLED


def test_pay_validation(customer_client: APIClient, customer: Customer, now: datetime) -> None:
    order = nasiya_order(customer, now)
    missing = pay(customer_client, order, tariff=None)
    assert missing.status_code == 400 and missing.json()["errors"][0]["field"] == "tariff"
    assert missing.json()["errors"][0]["code"] == "required"
    click = place(customer, fulfilment="pickup", provider="click", when=now + timedelta(seconds=1))
    other = customer_client.post(
        f"/api/v1/orders/{click.pk}/pay/",
        {"provider": "click", "tariff": "3 Default"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert other.status_code == 400 and other.json()["errors"][0]["field"] == "tariff"
    assert fake_nasiya.calls == []


def test_an_unavailable_or_unknown_tariff_is_refused_and_nothing_is_created(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    for tariff in ("12 Default", "99 Nothing"):
        with at(now + timedelta(seconds=10)):
            answer = pay(customer_client, order, tariff)
        assert answer.status_code == 409 and answer.json()["code"] == "nasiya_tariff_unavailable"
    assert call_count("create_contract") == 0
    assert Payment.objects.get(order=order).provider_txn_id == ""


def test_pay_of_an_unregistered_buyer_is_refused_with_the_registration_link(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now, fake={"uzum_nasiya": {"buyer": 1}})
    with at(now + timedelta(seconds=10)):
        answer = pay(customer_client, order)
    assert answer.status_code == 409 and answer.json()["code"] == "nasiya_registration_required"
    assert answer.json()["details"]["registration_url"].startswith("https://")
    assert call_count("create_contract") == 0


def test_no_contract_is_created_that_could_outlive_the_reservation_grace(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    with at(expires(order) - timedelta(seconds=60)):
        answer = pay(customer_client, order)
    assert answer.status_code == 409 and answer.json()["code"] == "order_expired"
    assert fake_nasiya.calls == []


def test_the_sign_deadline_is_clamped_to_the_reservation_and_drives_the_state(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    grace = timedelta(seconds=settings.PAYMENT_IN_FLIGHT_GRACE_SECONDS)
    # ten minutes of a 15-minute reservation are left: the contract is still started
    started = expires(order) - timedelta(minutes=10)
    payment = contracted(customer_client, order, started)
    clamped = expires(order) + grace - NASIYA_SETTLE_MARGIN
    assert started + uzum_nasiya_flow.sign_timeout() > clamped  # the plain timeout would overshoot
    assert deadline(payment) == clamped
    with at(started + timedelta(seconds=30)):
        pay_again = pay(customer_client, order).json()
    assert datetime.fromisoformat(pay_again["pay_by"]) == expires(order)  # earlier than the deadline
    # in flight until the deadline plus the margin, which is the end of the reservation's grace
    payment.refresh_from_db()
    assert selectors.in_flight(payment, clamped + NASIYA_SETTLE_MARGIN - timedelta(seconds=1))
    assert not selectors.in_flight(payment, clamped + NASIYA_SETTLE_MARGIN)
    assert clamped + NASIYA_SETTLE_MARGIN == expires(order) + grace
    # the clamped deadline cancels the unsigned contract
    with at(clamped - timedelta(seconds=1)):
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "unchanged"
    with at(clamped + timedelta(seconds=1)):
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "failed"
    payment.refresh_from_db()
    assert payment.error_code == "sign_expired"


def test_a_contract_needs_the_minimum_sign_window(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    minimum = timedelta(seconds=settings.UZUM_NASIYA_MIN_SIGN_SECS)
    grace = timedelta(seconds=settings.PAYMENT_IN_FLIGHT_GRACE_SECONDS)
    latest = expires(order) + grace - NASIYA_SETTLE_MARGIN - minimum  # the last instant that leaves enough
    assert uzum_nasiya_flow.contract_window_open(order, latest)
    assert not uzum_nasiya_flow.contract_window_open(order, latest + timedelta(seconds=1))
    with at(latest + timedelta(seconds=1)):
        answer = pay(customer_client, order)
    assert answer.status_code == 409 and answer.json()["code"] == "order_expired"
    assert fake_nasiya.calls == []
    assert deadline(contracted(customer_client, order, latest)) == latest + minimum


def test_the_phone_of_the_account_is_needed_to_pay(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    Customer.objects.filter(pk=customer.pk).update(phone=None)
    answer = pay(customer_client, order)
    assert answer.status_code == 409 and answer.json()["code"] == "phone_required"


def test_a_contract_in_flight_blocks_another_provider(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    contracted(customer_client, order, now + timedelta(seconds=10))
    with at(now + timedelta(seconds=20)):
        answer = customer_client.post(
            f"/api/v1/orders/{order.pk}/pay/",
            {"provider": "click"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        )
    assert answer.status_code == 409 and answer.json()["code"] == "payment_in_progress"
    assert selectors.inflight_payment(order.pk, now + timedelta(seconds=20)) is not None


# --- a lost or unreadable create answer ------------------------------------------------------------------


def test_a_lost_create_answer_is_alerted_and_blocks_a_new_create_until_the_window_has_passed(
    customer_client: APIClient,
    customer: Customer,
    now: datetime,
    raised: list[tuple[str, dict[str, Any], str]],
    django_capture_on_commit_callbacks: Any,
) -> None:
    order = nasiya_order(customer, now, fake={"uzum_nasiya": {"create": "unknown"}})
    Order.objects.filter(pk=order.pk).update(reservation_expires_at=now + timedelta(hours=2))
    with django_capture_on_commit_callbacks(execute=True), at(now + timedelta(seconds=10)):
        answer = pay(customer_client, order)
    assert answer.status_code == 503 and answer.json()["code"] == "provider_unavailable"
    payment = Payment.objects.get(order=order)
    assert payment.provider_txn_id == "" and payment.provider_state["create_unknown_at"]
    assert [event for event, _, _ in raised] == ["uzum_nasiya.create_unknown"]
    assert raised[0][1] == {"payment_id": payment.pk, "order_id": order.pk}  # ids only
    clear_scenario(order)
    with at(now + timedelta(minutes=5)):  # an orphan contract may still be signed: no second create yet
        assert pay(customer_client, order).status_code == 503
    assert call_count("create_contract") == 1
    later = now + timedelta(seconds=10) + uzum_nasiya_flow.sign_timeout() + NASIYA_SETTLE_MARGIN
    with at(later + timedelta(seconds=1)):
        retry = pay(customer_client, order)
    assert retry.status_code == 200, retry.json()
    fresh = Payment.objects.get(pk=retry.json()["payment_id"])
    payment.refresh_from_db()
    assert fresh.pk != payment.pk and fresh.provider_txn_id
    assert payment.status == "failed" and payment.error_code == "abandoned"


def test_a_create_nasiya_did_not_process_stores_nothing_and_the_next_tap_retries(
    customer_client: APIClient, customer: Customer, now: datetime, raised: list[Any]
) -> None:
    order = nasiya_order(customer, now, fake={"uzum_nasiya": {"create": "down"}})
    with at(now + timedelta(seconds=10)):
        assert pay(customer_client, order).status_code == 503
    payment = Payment.objects.get(order=order)
    assert "create_unknown_at" not in payment.provider_state and raised == []
    clear_scenario(order)
    with at(now + timedelta(seconds=20)):
        assert pay(customer_client, order).status_code == 200


def test_a_rejected_create_is_503_and_stores_nothing(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now, fake={"uzum_nasiya": {"create": "rejected"}})
    with at(now + timedelta(seconds=10)):
        answer = pay(customer_client, order)
    assert answer.status_code == 503
    assert Payment.objects.get(order=order).provider_txn_id == ""


def test_an_unreadable_create_answer_that_names_a_contract_cancels_it(
    customer_client: APIClient, customer: Customer, now: datetime, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = fake_nasiya.FakeUzumNasiya.create_contract
    made: list[int] = []

    def unreadable(self: fake_nasiya.FakeUzumNasiya, **kwargs: Any) -> Any:
        contract = original(self, **kwargs)
        made.append(contract.contract_id)
        raise NasiyaUnexpectedAnswer("no webview", contract_id=contract.contract_id)

    monkeypatch.setattr(fake_nasiya.FakeUzumNasiya, "create_contract", unreadable)
    order = nasiya_order(customer, now)
    with at(now + timedelta(seconds=10)):
        assert pay(customer_client, order).status_code == 503
    assert (
        fake_nasiya.FakeUzumNasiya().contract_status(made[0]).contract_status == protocol.CONTRACT_CANCELLED
    )
    payment = Payment.objects.get(order=order)
    assert payment.provider_txn_id == "" and "create_unknown_at" not in payment.provider_state


def test_an_orphan_that_cannot_be_cancelled_is_alerted_for_staff(
    customer_client: APIClient,
    customer: Customer,
    now: datetime,
    monkeypatch: pytest.MonkeyPatch,
    raised: list[tuple[str, dict[str, Any], str]],
    django_capture_on_commit_callbacks: Any,
) -> None:
    original = fake_nasiya.FakeUzumNasiya.create_contract

    def unreadable(self: fake_nasiya.FakeUzumNasiya, **kwargs: Any) -> Any:
        contract = original(self, **kwargs)
        raise NasiyaUnexpectedAnswer("no webview", contract_id=contract.contract_id)

    monkeypatch.setattr(fake_nasiya.FakeUzumNasiya, "create_contract", unreadable)
    order = nasiya_order(customer, now, fake={"uzum_nasiya": {"cancel": "down"}})
    with django_capture_on_commit_callbacks(execute=True), at(now + timedelta(seconds=10)):
        assert pay(customer_client, order).status_code == 503
    payment = Payment.objects.get(order=order)
    assert payment.provider_state["create_unknown_at"] and payment.provider_state["orphan_contract_id"]
    assert [event for event, _, _ in raised] == ["uzum_nasiya.create_unknown"]


# --- the outcome -----------------------------------------------------------------------------------------


def test_sign_then_sync_confirms_the_contract_and_pays_the_order(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    with at(now + timedelta(seconds=30)):  # not signed yet: nothing happens, nothing is confirmed
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "unchanged"
    assert call_count("confirm_contract") == 0
    fake_nasiya.sign(contract_id(payment))
    with at(now + timedelta(seconds=60)):
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "paid"
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == "paid" and payment.confirmed_at == now + timedelta(seconds=60)
    assert payment.provider_state["nasiya_contract_id"] == payment.provider_txn_id
    assert order.status == "processing" and call_count("confirm_contract") == 1
    assert remote_status(payment).contract_status == protocol.CONTRACT_ACTIVE
    with at(now + timedelta(seconds=90)):  # a second read changes nothing and confirms nothing again
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "unchanged"
    assert call_count("confirm_contract") == 1


def test_an_already_active_contract_is_paid_without_a_confirm(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    fake_nasiya.sign(contract_id(payment))
    fake_nasiya.set_status(contract_id(payment), protocol.CONTRACT_ACTIVE)
    with at(now + timedelta(seconds=60)):
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "paid"
    assert call_count("confirm_contract") == 0


def test_a_confirm_answered_4010_counts_as_active(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now, fake={"uzum_nasiya": {"confirm": "4010"}})
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    fake_nasiya.sign(contract_id(payment))
    with at(now + timedelta(seconds=60)):
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "paid"
    payment.refresh_from_db()
    assert payment.status == "paid"


def test_a_confirm_answered_4009_is_read_again_next_round(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now, fake={"uzum_nasiya": {"confirm": "4009"}})
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    fake_nasiya.sign(contract_id(payment))
    with at(now + timedelta(seconds=60)):
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "unchanged"
    payment.refresh_from_db()
    assert payment.status == "pending" and payment.provider_state["nasiya_signed"] is True
    clear_scenario(order)
    with at(now + timedelta(seconds=120)):
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "paid"


def test_a_confirm_that_cannot_be_sent_is_retried_and_the_payment_stays_in_flight(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now, fake={"uzum_nasiya": {"confirm": "1000"}})
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    fake_nasiya.sign(contract_id(payment))
    with at(now + timedelta(seconds=60)), pytest.raises(outbox.RetryLater):
        uzum_nasiya_flow.sync_payment(payment.pk)
    payment.refresh_from_db()
    assert payment.status == "pending"
    # signed and not confirmed: in flight long after the signing window, until Nasiya's answer is known
    far = deadline(payment) + timedelta(hours=3)
    assert selectors.in_flight(payment, far)
    assert payment_services.can_fail_unilaterally("uzum_nasiya", payment.provider_state, far) is False


def test_a_contract_in_moderation_stays_pending_and_in_flight(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    fake_nasiya.sign(contract_id(payment))
    fake_nasiya.set_status(contract_id(payment), protocol.CONTRACT_MODERATION)
    far = deadline(payment) + timedelta(hours=2)
    with at(far):
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "unchanged"
    payment.refresh_from_db()
    assert payment.status == "pending" and payment.provider_state["nasiya_status"] == 2
    assert selectors.in_flight(payment, far) and selectors.is_open(payment)
    assert call_count("cancel_contract") == 0 and call_count("confirm_contract") == 0
    # Nasiya's moderator approves: the contract is active and the order is paid (inside the grace? no: late)
    fake_nasiya.set_status(contract_id(payment), protocol.CONTRACT_ACTIVE)
    with at(far + timedelta(minutes=1)):
        assert uzum_nasiya_flow.sync_payment(payment.pk) in ("paid", "late_capture")


def test_the_sign_deadline_cancels_the_contract_and_then_fails_the_payment(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    with at(deadline(payment) - timedelta(seconds=1)):
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "unchanged"
    assert call_count("cancel_contract") == 0
    with at(deadline(payment) + timedelta(seconds=1)):
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "failed"
    payment.refresh_from_db()
    assert payment.status == "failed" and payment.error_code == "sign_expired"
    assert remote_status(payment).contract_status == protocol.CONTRACT_CANCELLED
    assert OrderEvent.objects.filter(order=order, type="payment_failed").count() == 1


def test_a_cancel_that_fails_keeps_the_payment_pending_and_is_retried(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now, fake={"uzum_nasiya": {"cancel": "4009"}})
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    late = deadline(payment) + timedelta(minutes=3)
    with at(late):
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "unchanged"
    payment.refresh_from_db()
    assert payment.status == "pending"  # the contract might still be signed: never failed unilaterally
    assert remote_status(payment).contract_status == protocol.CONTRACT_UNCONFIRMED
    clear_scenario(order)
    with at(late + timedelta(minutes=1)):
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "failed"
    payment.refresh_from_db()
    assert payment.status == "failed" and payment.error_code == "sign_expired"


def test_a_cancel_nasiya_did_not_process_is_deferred(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now, fake={"uzum_nasiya": {"cancel": "down"}})
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    with at(deadline(payment) + timedelta(seconds=5)), pytest.raises(outbox.RetryLater):
        uzum_nasiya_flow.sync_payment(payment.pk)
    payment.refresh_from_db()
    assert payment.status == "pending"


def test_a_contract_nasiya_cancelled_fails_the_payment(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    fake_nasiya.set_status(contract_id(payment), protocol.CONTRACT_CANCELLED)
    with at(now + timedelta(seconds=30)):
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "failed"
    payment.refresh_from_db()
    assert payment.status == "failed" and payment.error_code == "cancelled_by_provider"
    assert call_count("cancel_contract") == 0


def test_a_status_that_is_unavailable_defers_and_a_foreign_contract_is_a_mismatch(
    customer_client: APIClient,
    customer: Customer,
    now: datetime,
    raised: list[tuple[str, dict[str, Any], str]],
    django_capture_on_commit_callbacks: Any,
) -> None:
    order = nasiya_order(customer, now, fake={"uzum_nasiya": {"status": "down"}})
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    with pytest.raises(outbox.RetryLater):
        uzum_nasiya_flow.sync_payment(payment.pk)
    with django_capture_on_commit_callbacks(execute=True):
        assert uzum_nasiya_flow.apply_status(payment.pk, ContractStatus(1, 1, True)) == "mismatch"
    assert [event for event, _, _ in raised] == ["uzum_nasiya.status_mismatch"]
    payment.refresh_from_db()
    assert payment.status == "pending"


def test_a_cancelled_contract_of_a_paid_order_is_alerted_unless_a_refund_asked_for_it(
    customer_client: APIClient,
    customer: Customer,
    now: datetime,
    raised: list[tuple[str, dict[str, Any], str]],
    django_capture_on_commit_callbacks: Any,
) -> None:
    order, payment = paid_order(customer_client, customer, now)
    fake_nasiya.set_status(contract_id(payment), protocol.CONTRACT_CANCELLED)
    with django_capture_on_commit_callbacks(execute=True):
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "reverted"
    assert [event for event, _, _ in raised] == ["uzum_nasiya.cancelled_after_paid"]
    payment.refresh_from_db()
    assert payment.status == "paid"


def test_no_confirm_and_no_payment_while_the_fake_runs_under_the_production_settings(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    fake_nasiya.sign(contract_id(payment))
    with override_settings(DEV_FEATURES_ALLOWED=False):
        assert "uzum_nasiya" not in integration_modes.payable_providers()
        assert uzum_nasiya_flow.sync_payment(payment.pk) == "unchanged"
        assert uzum_nasiya_flow.reconcile() == {"payments": 0, "refunds": 0}
        assert tasks.reconcile_uzum_nasiya() == {"payments": 0, "refunds": 0}
    assert call_count("confirm_contract") == 0
    payment.refresh_from_db()
    assert payment.status == "pending"


# --- the state rule --------------------------------------------------------------------------------------


def test_the_state_rule_follows_the_sign_window() -> None:
    start = real_now()
    state = {
        "contract_created_at": start.isoformat(),
        "sign_deadline": (start + timedelta(minutes=15)).isoformat(),
    }
    assert nasiya_contract_over({}, start) is True  # no contract: nothing is in flight
    assert nasiya_contract_over(state, start + timedelta(minutes=16)) is False
    assert nasiya_contract_over(state, start + timedelta(minutes=17, seconds=1)) is True
    signed = {**state, "nasiya_status": 0, "nasiya_signed": True}
    assert nasiya_contract_over(signed, start + timedelta(days=1)) is False
    moderation = {**state, "nasiya_status": 2, "nasiya_signed": True}
    assert nasiya_contract_over(moderation, start + timedelta(days=1)) is False
    unsigned = {**state, "nasiya_status": 0, "nasiya_signed": False}
    assert nasiya_contract_over(unsigned, start + timedelta(days=1)) is True
    assert nasiya_contract_over({**signed, "contract_cancelled_at": start.isoformat()}, start) is True
    assert nasiya_contract_over({**state, "sign_deadline": "garbage"}, start) is False  # never guess "over"


def test_a_contract_in_flight_blocks_customer_cancel_until_the_window_is_over(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    with at(now + timedelta(seconds=30)):
        answer = customer_client.post(
            f"/api/v1/orders/{order.pk}/cancel/", format="json", HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4())
        )
        assert answer.status_code == 409 and answer.json()["code"] == "payment_in_progress"
        detail = customer_client.get(f"/api/v1/me/orders/{order.pk}/").json()
        assert detail["actions"]["cancel"] is False and detail["payment"]["in_progress"] is True
    with pytest.raises(PaymentInProgress):
        services.cancel_by_customer(order.pk, customer.pk, at=now + timedelta(seconds=30))
    over = deadline(payment) + timedelta(minutes=3)
    with at(over):
        assert (
            customer_client.post(
                f"/api/v1/orders/{order.pk}/cancel/", format="json", HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4())
            ).status_code
            == 200
        )


def test_the_customers_cancel_frees_the_unsigned_contract(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    over = deadline(payment) + timedelta(minutes=3)
    services.cancel_by_customer(order.pk, customer.pk, at=over)
    payment.refresh_from_db()
    assert payment.status == "failed" and payment.error_code == "cancelled"
    assert OutboxMessage.objects.filter(topic=SYNC_TOPIC, payload__payment_id=payment.pk).count() == 1
    with at(over + timedelta(seconds=5)):
        assert sync_messages() == 1
    assert remote_status(payment).contract_status == protocol.CONTRACT_CANCELLED
    payment.refresh_from_db()
    assert payment.provider_state["final_checked"] and payment.provider_state["contract_cancelled_at"]
    with at(over + timedelta(seconds=30)):
        assert uzum_nasiya_flow.reconcile()["payments"] == 0  # nothing left to ask about


def test_an_admin_cancel_cancels_an_unsigned_contract_that_stays_in_flight(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    with at(now + timedelta(seconds=30)):
        services.cancel_order(order.pk, "mijoz so‘radi", admin().pk)
    payment.refresh_from_db()
    assert payment.status == "pending"  # in flight: never failed unilaterally
    with at(now + timedelta(seconds=40)):
        assert sync_messages() == 1
    assert remote_status(payment).contract_status == protocol.CONTRACT_CANCELLED
    payment.refresh_from_db()
    assert payment.status == "failed" and payment.error_code == "cancelled"


def test_expiry_leaves_a_signed_contract_alone_and_cancels_an_unsigned_one(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    signed_order = nasiya_order(customer, now, fake={"uzum_nasiya": {"confirm": "4009"}})
    signed = contracted(customer_client, signed_order, now + timedelta(seconds=5))
    fake_nasiya.sign(contract_id(signed))
    with at(now + timedelta(seconds=30)):
        assert (
            uzum_nasiya_flow.sync_payment(signed.pk) == "unchanged"
        )  # signed, the confirm is refused (4009)
    end = expires(signed_order)
    # inside the grace the order is not expired
    assert services.expire_reservation(signed_order.pk, at=end + timedelta(seconds=30)) is False
    signed.refresh_from_db()
    # a contract the customer signed is never failed by the expiry
    assert services.expire_reservation(signed_order.pk, at=end + timedelta(minutes=10)) is True
    signed.refresh_from_db()
    assert signed.status == "pending"
    with at(end + timedelta(minutes=11)):
        uzum_nasiya_flow.sync_payment(
            signed.pk
        )  # the order is gone: a dead contract is cancelled, not confirmed
    signed.refresh_from_db()
    assert call_count("confirm_contract") == 1  # only the first try: a dead contract is never confirmed
    assert signed.status == "failed" and remote_status(signed).contract_status == protocol.CONTRACT_CANCELLED


def test_expiry_of_an_unsigned_contract_fails_it_and_asks_for_the_cancel(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    end = expires(order)
    assert services.expire_reservation(order.pk, at=end + timedelta(minutes=6))
    payment.refresh_from_db()
    assert payment.status == "failed" and payment.error_code == "expired"
    with at(end + timedelta(minutes=7)):
        assert sync_messages() == 1
    assert remote_status(payment).contract_status == protocol.CONTRACT_CANCELLED


def test_a_late_activation_after_the_order_was_cancelled_is_refunded(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    over = deadline(payment) + timedelta(minutes=3)
    services.cancel_by_customer(order.pk, customer.pk, at=over)
    # the customer had signed in the WebView and Nasiya activated it before our cancel went out
    fake_nasiya.sign(contract_id(payment))
    fake_nasiya.set_status(contract_id(payment), protocol.CONTRACT_ACTIVE)
    with at(over + timedelta(seconds=10)):
        assert sync_messages() == 1
    payment.refresh_from_db()
    assert payment.status == "paid" and payment.error_code == "late_capture"
    refund = Refund.objects.get(payment=payment)
    assert refund.state == "requested" and refund.origin == "late_capture"
    run_refunds(order)
    refund.refresh_from_db()
    payment.refresh_from_db()
    assert refund.state == "succeeded" and payment.status == "refunded"
    assert remote_status(payment).contract_status == protocol.CONTRACT_CANCELLED


def test_a_superseded_contract_that_nasiya_activated_anyway_is_a_late_capture(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    first = contracted(customer_client, order, now + timedelta(seconds=5))
    contracted(customer_client, order, now + timedelta(seconds=30), tariff="6 Default")
    fake_nasiya.set_status(
        contract_id(first), protocol.CONTRACT_ACTIVE
    )  # cancelled yet activated: Nasiya says
    with at(now + timedelta(seconds=60)):
        assert (
            uzum_nasiya_flow.apply_status(
                first.pk, ContractStatus(contract_id(first), protocol.CONTRACT_ACTIVE, True)
            )
            == "late_capture"
        )
    first.refresh_from_db()
    assert first.status == "paid" and first.error_code == "late_capture"
    assert Refund.objects.filter(payment=first, origin="late_capture").exists()


# --- the return page and the beat ------------------------------------------------------------------------


def test_the_order_page_asks_for_one_sync_per_window(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    base = now.replace(second=(now.second // 15) * 15) + timedelta(seconds=60)
    for offset in (1, 2, 3):
        with at(base + timedelta(seconds=offset)):
            assert customer_client.get(f"/api/v1/me/orders/{order.pk}/").status_code == 200
    assert OutboxMessage.objects.filter(topic=SYNC_TOPIC, payload__payment_id=payment.pk).count() == 1
    with at(base + timedelta(seconds=16)):
        assert customer_client.get(f"/api/v1/me/orders/{order.pk}/").status_code == 200
    assert OutboxMessage.objects.filter(topic=SYNC_TOPIC, payload__payment_id=payment.pk).count() == 2
    fake_nasiya.sign(contract_id(payment))
    with at(base + timedelta(seconds=20)):
        assert sync_messages() == 2
    payment.refresh_from_db()
    assert payment.status == "paid"  # the return page resolved without the beat


def test_the_order_page_asks_for_nothing_without_a_pending_contract(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)  # a pending Nasiya payment without a contract
    assert customer_client.get(f"/api/v1/me/orders/{order.pk}/").status_code == 200
    click = place(customer, fulfilment="pickup", provider="click", when=now)
    assert customer_client.get(f"/api/v1/me/orders/{click.pk}/").status_code == 200
    assert OutboxMessage.objects.filter(topic=SYNC_TOPIC).count() == 0


def test_reconcile_syncs_pending_and_recently_failed_payments(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    fake_nasiya.sign(contract_id(payment))
    assert tasks.reconcile_uzum_nasiya() == {"payments": 1, "refunds": 0}
    payment.refresh_from_db()
    assert payment.status == "paid"
    failed_order = place(customer, fulfilment="pickup", provider=NASIYA, when=now + timedelta(seconds=2))
    failed = contracted(customer_client, failed_order, now + timedelta(seconds=10))
    payment_services.fail_payment(failed.pk, "abandoned", now + timedelta(seconds=20))
    assert (
        uzum_nasiya_flow.reconcile(now + timedelta(hours=1))["payments"] == 1
    )  # a late activation is possible
    assert uzum_nasiya_flow.reconcile(now + timedelta(hours=25))["payments"] == 0  # beyond the window


# --- refunds ---------------------------------------------------------------------------------------------


def test_a_refund_reads_the_contract_then_cancels_it(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order, payment = paid_order(customer_client, customer, now)
    services.cancel_order(order.pk, "qaytarish", admin().pk)
    refund = Refund.objects.get(payment=payment)
    assert refund.state == "requested" and refund.manual_reason == ""
    run_refunds(order)
    refund.refresh_from_db()
    payment.refresh_from_db()
    assert refund.state == "succeeded" and payment.status == "refunded"
    assert refund.provider_refund_id == payment.provider_txn_id
    methods = [name for name, _ in fake_nasiya.calls]
    assert methods.index("contract_status", methods.index("confirm_contract")) < methods.index(
        "cancel_contract"
    )
    assert remote_status(payment).contract_status == protocol.CONTRACT_CANCELLED
    assert OrderEvent.objects.filter(order=order, type="refund_succeeded").count() == 1


def test_a_contract_nasiya_already_cancelled_is_not_cancelled_again(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order, payment = paid_order(customer_client, customer, now)
    fake_nasiya.FakeUzumNasiya().cancel_contract(contract_id(payment))  # cancelled in the cabinet
    before = call_count("cancel_contract")
    services.cancel_order(order.pk, "qaytarish", admin().pk)
    run_refunds(order)
    refund = Refund.objects.get(payment=payment)
    assert refund.state == "succeeded" and call_count("cancel_contract") == before


def test_a_cancel_nasiya_refuses_makes_the_refund_manual(
    customer_client: APIClient,
    customer: Customer,
    now: datetime,
    raised: list[tuple[str, dict[str, Any], str]],
    django_capture_on_commit_callbacks: Any,
) -> None:
    order, payment = paid_order(customer_client, customer, now, fake={"uzum_nasiya": {"cancel": "4009"}})
    services.cancel_order(order.pk, "qaytarish", admin().pk)
    with django_capture_on_commit_callbacks(execute=True):
        run_refunds(order)
    refund = Refund.objects.get(payment=payment)
    payment.refresh_from_db()
    assert refund.state == "manual_required"
    assert refund.manual_reason == enums.RefundManualReason.UZUM_NASIYA_CANCEL_REFUSED
    assert payment.status == "paid"
    assert [(event, fields["code"]) for event, fields, _ in raised] == [
        ("uzum_nasiya.refund_cancel_refused", "4009")
    ]
    # staff settle it in the Nasiya cabinet and resolve it
    result = services.resolve_refund(refund.pk, "succeeded", admin().pk)
    assert result.state == "succeeded"


def test_a_refund_of_an_unknown_contract_is_manual_too(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order, payment = paid_order(customer_client, customer, now)
    fake_nasiya.reset()  # Nasiya no longer knows the contract: 4004
    services.cancel_order(order.pk, "qaytarish", admin().pk)
    run_refunds(order)
    refund = Refund.objects.get(payment=payment)
    assert refund.state == "manual_required"
    assert refund.manual_reason == enums.RefundManualReason.UZUM_NASIYA_CANCEL_REFUSED


def test_a_lost_cancel_answer_is_read_back_and_never_resent_blind(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order, payment = paid_order(customer_client, customer, now, fake={"uzum_nasiya": {"cancel": "unknown"}})
    services.cancel_order(order.pk, "qaytarish", admin().pk)
    run_refunds(order)
    refund = Refund.objects.get(payment=payment)
    assert refund.state == "submitting" and refund.provider_state["sent_unknown_at"]
    clear_scenario(order)
    Refund.objects.filter(pk=refund.pk).update(last_attempt_at=timeutils.now() - timedelta(minutes=10))
    uzum_nasiya_flow.reconcile()  # the contract is read first: cancelled, so nothing is sent
    refund.refresh_from_db()
    payment.refresh_from_db()
    assert refund.state == "succeeded" and payment.status == "refunded"
    assert call_count("cancel_contract") == 1


def test_a_cancel_that_never_left_is_released_and_deferred(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order, payment = paid_order(customer_client, customer, now, fake={"uzum_nasiya": {"cancel": "down"}})
    services.cancel_order(order.pk, "qaytarish", admin().pk)
    message = OutboxMessage.objects.get(topic="refund.submit", payload__order_id=order.pk)
    with pytest.raises(outbox.RetryLater):
        tasks.handle_refund_submit(message)
    refund = Refund.objects.get(payment=payment)
    assert refund.state == "requested"  # released: the next delivery reads and cancels again
    clear_scenario(order)
    tasks.handle_refund_submit(message)
    refund.refresh_from_db()
    assert refund.state == "succeeded"


def test_a_fake_nasiya_under_the_production_settings_refunds_by_hand(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order, payment = paid_order(customer_client, customer, now)
    with override_settings(DEV_FEATURES_ALLOWED=False):
        services.cancel_order(order.pk, "qaytarish", admin().pk)
    refund = Refund.objects.get(payment=payment)
    assert refund.state == "manual_required"
    assert refund.manual_reason == enums.RefundManualReason.UZUM_NASIYA_FAKE
    assert call_count("cancel_contract") == 0


# --- the dev simulator -----------------------------------------------------------------------------------


def test_the_dev_simulator_signs_the_contract_and_runs_the_sync(
    dev_routes: None, customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    response = customer_client.post(
        f"/api/v1/dev/payments/{order.pk}/simulate/",
        {"outcome": "success", "provider": "uzum_nasiya"},
        format="json",
    )
    assert response.status_code == 200, response.json()
    steps = response.json()["steps"]
    assert [step["call"] for step in steps] == ["sign", "sync"]
    assert steps[1]["response"] == {"outcome": "paid"}
    payment.refresh_from_db()
    assert payment.status == "paid"


def test_the_dev_simulator_can_decline(
    dev_routes: None, customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = nasiya_order(customer, now)
    payment = contracted(customer_client, order, now + timedelta(seconds=5))
    response = customer_client.post(
        f"/api/v1/dev/payments/{order.pk}/simulate/",
        {"outcome": "fail", "provider": "uzum_nasiya"},
        format="json",
    )
    assert [step["call"] for step in response.json()["steps"]] == ["cancel", "sync"]
    payment.refresh_from_db()
    assert payment.status == "failed" and payment.error_code == "cancelled_by_provider"


# --- one contract, whatever the number of taps -----------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_two_taps_at_once_create_exactly_one_contract(
    customer: Customer, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_policies()
    order = nasiya_order(customer, timeutils.now())
    inside = threading.Event()
    release = threading.Event()
    original = fake_nasiya.FakeUzumNasiya.create_contract

    def slow(self: fake_nasiya.FakeUzumNasiya, **kwargs: Any) -> Any:
        inside.set()
        assert release.wait(10)
        return original(self, **kwargs)

    monkeypatch.setattr(fake_nasiya.FakeUzumNasiya, "create_contract", slow)
    errors: list[BaseException] = []

    def tap() -> None:
        from django.db import connection

        try:
            uzum_nasiya_flow.prepare_contract(
                order.pk, customer=customer, tariff="3 Default", return_url="https://shop.test/return"
            )
        except BaseException as exc:  # noqa: BLE001 - reported to the test thread
            errors.append(exc)
        finally:
            connection.close()

    first = threading.Thread(target=tap)
    first.start()
    assert inside.wait(10)
    tap()  # the second tap finds the advisory lock busy and leaves what is stored to the handler
    release.set()
    first.join(10)
    assert errors == []
    assert [name for name, _ in fake_nasiya.calls].count("create_contract") == 1
    assert Payment.objects.filter(order=order).exclude(provider_txn_id="").count() == 1
