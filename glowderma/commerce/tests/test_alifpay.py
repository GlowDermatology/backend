"""Alifpay end to end over the fake (docs/integrations/alifpay.md): pay, the signed webhook (a hint only), the
invoice sync, the state rule against Click / Payme / cancel / expiry, late captures, reversals, refunds,
reconcile, the public limits."""

from __future__ import annotations

import ipaddress
import json
import threading
import uuid
from datetime import datetime, timedelta
from typing import Any

import pytest
from django.conf import settings
from django.db import connection
from django.test import override_settings
from rest_framework.test import APIClient

from glowderma.accounts.models import Customer
from glowderma.commerce import alifpay_flow, payment_ref, services, tasks
from glowderma.commerce.models import Order, OrderEvent
from glowderma.commerce.tests.support import admin, place, product, seed_policies
from glowderma.commerce.tests.webhook_support import at, payme, prepare, real_now, ref, tiyin
from glowderma.core import alerts, enums, integration_modes, timeutils
from glowderma.core.models import OutboxMessage
from glowderma.integrations.alifpay import fake as fake_alifpay
from glowderma.integrations.alifpay import protocol
from glowderma.integrations.alifpay import sandbox as alifpay_sandbox
from glowderma.integrations.alifpay.ports import InvoiceStatus
from glowderma.integrations.models import WebhookInbox
from glowderma.integrations.payme import sandbox as payme_sandbox
from glowderma.payments.models import Payment, Refund

pytestmark = pytest.mark.django_db
WEBHOOK = "/api/v1/webhooks/alifpay/"
ALIFPAY = enums.PaymentProvider.ALIFPAY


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


def pay(client: APIClient, order: Order, **extra: Any) -> Any:
    return client.post(
        f"/api/v1/orders/{order.pk}/pay/",
        {"provider": "alifpay"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        **extra,
    )


def expires(order: Order) -> datetime:
    assert order.reservation_expires_at is not None
    return order.reservation_expires_at


def alifpay_order(customer: Customer, now: datetime, **kwargs: Any) -> Order:
    return place(customer, fulfilment="pickup", provider=ALIFPAY, when=now, **kwargs)


def invoiced(client: APIClient, order: Order, when: datetime) -> Payment:
    with at(when):
        body = pay(client, order).json()
    payment = Payment.objects.get(pk=body["payment_id"])
    assert payment.provider_txn_id, body
    return payment


def webhook(
    order: Order,
    payment: Payment,
    *,
    status: str = protocol.SUCCEEDED,
    secret: str | None = None,
    reference: str | None = None,
    raw: bytes | None = None,
    signature: str | None = None,
    **fields: Any,
) -> Any:
    body = alifpay_sandbox.invoice_body(
        invoice_id=fields.pop("invoice_id", payment.provider_txn_id),
        price=tiyin(order),
        payment_id=str(uuid.uuid4()),
        status=status,
        **fields,
    )
    signed_raw, headers = alifpay_sandbox.signed(body, secret or settings.ALIFPAY_WEBHOOK_SECRET)
    return post_raw(
        f"{WEBHOOK}?ref={reference or payment_ref.build(order.pk)}",
        raw if raw is not None else signed_raw,
        signature or headers[protocol.SIGNATURE_HEADER],
    )


def post_raw(url: str, raw: bytes, signature: str) -> Any:
    """POST the exact bytes of ``raw`` (they are UTF-8 JSON text, so the client sends them back unchanged)."""
    return APIClient().generic(
        "POST", url, raw.decode("utf-8"), content_type="application/json", HTTP_SIGNATURE=signature
    )


def sync_messages() -> int:
    count = 0
    for message in OutboxMessage.objects.filter(topic="alifpay.sync_invoice", status="pending").order_by(
        "id"
    ):
        tasks.sync_alifpay_invoice(message)
        OutboxMessage.objects.filter(pk=message.pk).update(status="done")
        count += 1
    return count


def run_refunds(order: Order) -> None:
    for message in OutboxMessage.objects.filter(
        topic="refund.submit", status="pending", payload__order_id=order.pk
    ).order_by("id"):
        tasks.handle_refund_submit(message)
        OutboxMessage.objects.filter(pk=message.pk).update(status="done")


def call_count(method: str) -> int:
    return [name for name, _ in fake_alifpay.calls].count(method)


def paid_order(client: APIClient, customer: Customer, now: datetime, **kwargs: Any) -> tuple[Order, Payment]:
    order = alifpay_order(customer, now, **kwargs)
    payment = invoiced(client, order, now + timedelta(seconds=5))
    fake_alifpay.pay(payment.provider_txn_id)
    assert alifpay_flow.sync_payment(payment.pk) == "paid"
    order.refresh_from_db()
    return order, payment


# --- pay -------------------------------------------------------------------------------------------------


def test_pay_creates_one_invoice_and_hands_out_its_link_again(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    with at(now + timedelta(seconds=10)):
        first = pay(customer_client, order, HTTP_ACCEPT_LANGUAGE="ru").json()
    with at(now + timedelta(seconds=40)):
        second = pay(customer_client, order).json()
    assert first["provider"] == "alifpay" and first["web_url"] == second["web_url"]
    assert first["payment_id"] == second["payment_id"] and first["app_url"] is None
    assert call_count("create_invoice") == 1
    payment = Payment.objects.get(pk=first["payment_id"])
    assert first["web_url"].endswith(f"/?invoice={payment.provider_txn_id}")
    assert set(payment.provider_state) >= {"invoice_created_at", "invoice_expires_at", "checkout_url", "ref"}
    assert payment.provider_state["ref"] == payment_ref.build(order.pk)
    status = fake_alifpay.FakeAlifpay().get_invoice(payment.provider_txn_id)
    assert status.price == tiyin(order)  # tiyin, never so'm
    assert datetime.fromisoformat(first["pay_by"]) <= datetime.fromisoformat(
        payment.provider_state["invoice_expires_at"]
    )


def test_the_invoice_body_names_the_order_and_the_webhook(
    customer_client: APIClient, customer: Customer, now: datetime, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: dict[str, Any] = {}
    original = fake_alifpay.FakeAlifpay.create_invoice

    def spy(self: fake_alifpay.FakeAlifpay, **kwargs: Any) -> Any:
        sent.update(kwargs)
        return original(self, **kwargs)

    monkeypatch.setattr(fake_alifpay.FakeAlifpay, "create_invoice", spy)
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=10))
    assert sent["title"] == f"Glow Derma #{order.pk}" and sent["amount_tiyin"] == tiyin(order)
    assert sent["redirect_url"] == sent["cancel_url"] and sent["redirect_url"].startswith("https://")
    assert sent["webhook_url"].endswith(f"/api/v1/webhooks/alifpay/?ref={payment_ref.build(order.pk)}")
    assert sent["timeout"] == settings.ALIFPAY_INVOICE_TIMEOUT_SECS
    assert sent["meta"] == {"order_id": order.pk, "payment_id": payment.pk}


def test_pay_when_alifpay_loses_the_answer_stores_nothing_and_the_next_tap_creates_afresh(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now, fake={"alifpay": {"create": "unknown"}})
    with at(now + timedelta(seconds=10)):
        answer = pay(customer_client, order)
    assert answer.status_code == 503 and answer.json()["code"] == "provider_unavailable"
    payment = Payment.objects.get(order=order)
    assert payment.provider_txn_id == "" and "invoice_created_at" not in payment.provider_state
    Order.objects.filter(pk=order.pk).update(metadata={})
    with at(now + timedelta(seconds=20)):
        assert pay(customer_client, order).status_code == 200
    assert call_count("create_invoice") == 2  # the lost one is an orphan nobody holds a link to


def test_no_invoice_is_created_that_could_outlive_the_reservation_grace(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    with at(expires(order) - timedelta(seconds=60)):
        answer = pay(customer_client, order)
    assert answer.status_code == 409 and answer.json()["code"] == "order_expired"
    assert fake_alifpay.calls == []
    assert Payment.objects.get(order=order).provider_txn_id == ""


def test_a_spent_invoice_is_replaced_by_a_new_payment(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    first = invoiced(customer_client, order, now + timedelta(seconds=5))
    over = datetime.fromisoformat(first.provider_state["invoice_expires_at"]) + timedelta(minutes=3)
    Order.objects.filter(pk=order.pk).update(reservation_expires_at=over + timedelta(minutes=20))
    second = invoiced(customer_client, order, over)
    first.refresh_from_db()
    assert (first.status, first.error_code) == ("failed", "abandoned") and second.pk != first.pk
    assert second.provider_txn_id != first.provider_txn_id and call_count("create_invoice") == 2


def test_between_the_timeout_and_the_margin_no_second_invoice_is_created(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    first = invoiced(customer_client, order, now + timedelta(seconds=5))
    ended = datetime.fromisoformat(first.provider_state["invoice_expires_at"])
    Order.objects.filter(pk=order.pk).update(reservation_expires_at=ended + timedelta(minutes=30))
    with at(ended + timedelta(seconds=30)):  # the debit may still be settling
        answer = pay(customer_client, order)
    assert answer.status_code == 409 and answer.json()["code"] == "payment_in_progress"
    assert call_count("create_invoice") == 1


def test_an_amount_outside_alifpays_range_is_refused_before_any_row_is_written(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    for price in (100, 300_000_000):
        order = place(
            customer,
            [(product(price=price), 1)],
            fulfilment="pickup",
            provider=ALIFPAY,
            when=now,
        )
        Payment.objects.filter(order=order).delete()
        with at(now + timedelta(seconds=5)):
            answer = pay(customer_client, order)
        assert answer.status_code == 409 and answer.json()["code"] == "amount_out_of_range", answer.json()
        assert answer.json()["details"] == {"provider": "alifpay", "min": 500, "max": 200_000_000}
        assert Payment.objects.filter(order=order).count() == 0
        services.cancel_by_customer(order.pk, customer.pk, at=now + timedelta(seconds=6))
    assert fake_alifpay.calls == []


def test_a_return_url_that_is_not_https_is_never_sent(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    with (
        override_settings(PAYMENT_RETURN_URL="http://glowderma.test/pay/return"),
        at(now + timedelta(seconds=5)),
    ):
        answer = pay(customer_client, order)
    assert answer.status_code == 503 and answer.json()["code"] == "provider_unavailable"
    assert fake_alifpay.calls == []
    assert Payment.objects.get(order=order).provider_txn_id == ""


# --- the webhook is a signed hint ------------------------------------------------------------------------


def test_a_webhook_with_a_bad_signature_is_refused_stored_and_alerted(
    customer_client: APIClient,
    customer: Customer,
    now: datetime,
    raised: list[tuple[str, dict[str, Any], str]],
    django_capture_on_commit_callbacks: Any,
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    with django_capture_on_commit_callbacks(execute=True):
        answer = webhook(order, payment, secret="not-the-secret")  # noqa: S106 - a wrong test secret
    assert answer.status_code == 401
    assert OutboxMessage.objects.filter(topic="alifpay.sync_invoice").count() == 0
    (row,) = WebhookInbox.objects.filter(provider="alifpay")
    assert row.event_key.startswith("rejected:") and row.result["error_code"] == "bad_signature"
    assert "ref" not in row.path and row.raw_body == ""
    assert [event for event, _, _ in raised] == ["alifpay.webhook_bad_signature"]
    assert all(isinstance(value, int) for value in raised[0][1].values())  # ids only


def test_a_missing_signature_header_is_refused(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    body = alifpay_sandbox.invoice_body(invoice_id=payment.provider_txn_id, price=tiyin(order))
    answer = APIClient().generic(
        "POST", f"{WEBHOOK}?ref={ref(order)}", json.dumps(body), content_type="application/json"
    )
    assert answer.status_code == 401


def test_the_signature_covers_the_raw_bytes_not_the_json(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    body = alifpay_sandbox.invoice_body(
        invoice_id=payment.provider_txn_id, price=tiyin(order), payment_id=str(uuid.uuid4())
    )
    compact, headers = alifpay_sandbox.signed(body, settings.ALIFPAY_WEBHOOK_SECRET)
    reserialised = json.dumps(body, indent=2).encode()  # the same JSON, other bytes
    assert json.loads(reserialised) == json.loads(compact)
    refused = webhook(order, payment, raw=reserialised, signature=headers[protocol.SIGNATURE_HEADER])
    assert refused.status_code == 401
    # signed as those exact bytes it verifies: Alifpay's formatting is whatever it is
    accepted = webhook(
        order,
        payment,
        raw=reserialised,
        signature=protocol.sign(settings.ALIFPAY_WEBHOOK_SECRET, reserialised),
    )
    assert accepted.status_code == 200 and accepted.json() == {"ok": True}


def test_an_oversized_body_is_refused(customer_client: APIClient, customer: Customer, now: datetime) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    big = b'{"pad":"' + b"x" * 20_000 + b'"}'
    answer = webhook(order, payment, raw=big, signature=protocol.sign(settings.ALIFPAY_WEBHOOK_SECRET, big))
    assert answer.status_code == 413


@pytest.mark.parametrize("reference", ["garbage", "1-0000000000", "", "10-abcdef0123"])
def test_a_foreign_or_invalid_ref_is_acknowledged_and_ignored(
    customer_client: APIClient, customer: Customer, now: datetime, reference: str
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    answer = webhook(order, payment, reference=reference or "x")
    assert answer.status_code == 200 and answer.json() == {"ok": True, "ignored": True}
    assert OutboxMessage.objects.filter(topic="alifpay.sync_invoice").count() == 0
    (row,) = WebhookInbox.objects.filter(provider="alifpay")
    assert row.result["error_code"] == "foreign_order"


def test_an_unknown_invoice_of_a_known_order_is_acknowledged_and_ignored(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    answer = webhook(order, payment, invoice_id=str(uuid.uuid4()))
    assert answer.status_code == 200 and answer.json() == {"ok": True, "ignored": True}
    assert OutboxMessage.objects.filter(topic="alifpay.sync_invoice").count() == 0


def test_a_duplicate_delivery_enqueues_one_sync(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    body = alifpay_sandbox.invoice_body(
        invoice_id=payment.provider_txn_id, price=tiyin(order), payment_id=str(uuid.uuid4())
    )
    raw, headers = alifpay_sandbox.signed(body, settings.ALIFPAY_WEBHOOK_SECRET)
    for _ in range(2):  # Alifpay retries until it gets a 200
        answer = post_raw(f"{WEBHOOK}?ref={ref(order)}", raw, headers[protocol.SIGNATURE_HEADER])
        assert answer.status_code == 200
    assert OutboxMessage.objects.filter(topic="alifpay.sync_invoice").count() == 1
    rows = WebhookInbox.objects.filter(provider="alifpay").order_by("id")
    assert [row.result["outcome"] for row in rows] == ["accepted", "duplicate"]
    stored = dict(rows[0].payload or {})
    assert stored["invoice_id"] == payment.provider_txn_id
    assert "payment" not in stored and rows[0].event_key.startswith(f"{order.pk}:")


def test_the_stored_payload_keeps_only_the_allow_listed_fields(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    assert webhook(order, payment, pan="8600123412341234", phone="+998901234567").status_code == 200
    (row,) = WebhookInbox.objects.filter(provider="alifpay")
    stored = json.dumps(row.payload)
    assert "8600" not in stored and "998901234567" not in stored


def test_a_forged_success_webhook_pays_nothing(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    assert webhook(order, payment).status_code == 200  # signed, but Alifpay's invoice is unpaid
    assert sync_messages() == 1
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == "pending" and order.status == "awaiting_payment"


def test_a_success_webhook_pays_the_order_once(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    fake_alifpay.pay(payment.provider_txn_id)
    assert webhook(order, payment).status_code == 200
    assert sync_messages() == 1
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == "paid" and order.status == "processing"
    assert payment.provider_txn_id == payment.provider_txn_id.lower()
    assert OrderEvent.objects.filter(order=order, type="payment_confirmed").count() == 1
    assert alifpay_flow.sync_payment(payment.pk) == "unchanged"


def test_a_payment_shaped_webhook_without_an_invoice_id_syncs_the_pending_payment(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    fake_alifpay.pay(payment.provider_txn_id)
    body = {"id": str(uuid.uuid4()), "amount": tiyin(order), "status": "SUCCEEDED"}
    raw, headers = alifpay_sandbox.signed(body, settings.ALIFPAY_WEBHOOK_SECRET)
    answer = post_raw(f"{WEBHOOK}?ref={ref(order)}", raw, headers[protocol.SIGNATURE_HEADER])
    assert answer.status_code == 200
    assert sync_messages() == 1
    payment.refresh_from_db()
    assert payment.status == "paid"


@override_settings(DEV_FEATURES_ALLOWED=False)
def test_a_fake_alifpay_under_the_production_settings_takes_no_webhook(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    assert "alifpay" not in integration_modes.payable_providers()
    assert integration_modes.callbacks_refused("alifpay")
    order = alifpay_order(customer, now)
    payment = Payment.objects.get(order=order)
    answer = webhook(order, payment)
    assert answer.status_code == 403
    (row,) = WebhookInbox.objects.filter(provider="alifpay")
    assert row.result["error_code"] == "fake_mode"


@override_settings(ALIFPAY_ALLOWED_IPS=[ipaddress.ip_network("203.0.113.0/24")])
def test_the_optional_ip_allow_list_is_enforced(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    assert webhook(order, payment).status_code == 403


# --- a failed attempt is not the end ---------------------------------------------------------------------


def test_a_failure_webhook_while_the_invoice_is_alive_leaves_the_payment_pending(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    fake_alifpay.fail(payment.provider_txn_id)
    assert webhook(order, payment, status=protocol.DECLINED).status_code == 200
    with at(now + timedelta(seconds=60)):
        assert sync_messages() == 1
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == "pending" and order.status == "awaiting_payment"
    assert payment.provider_state["alifpay_status"] == "DECLINED"
    fake_alifpay.pay(payment.provider_txn_id)  # the customer retries with another card on the same invoice
    with at(now + timedelta(seconds=120)):
        assert alifpay_flow.sync_payment(payment.pk) == "paid"


def test_an_invoice_nobody_paid_fails_once_it_is_over(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    with at(now + timedelta(minutes=5)):
        assert alifpay_flow.sync_payment(payment.pk) == "unchanged"
    with at(now + timedelta(minutes=16)):  # ended at +15 min 5 s, the margin runs 2 more minutes
        assert alifpay_flow.sync_payment(payment.pk) == "unchanged"
    with at(now + timedelta(minutes=18)):
        assert alifpay_flow.sync_payment(payment.pk) == "failed"
    payment.refresh_from_db()
    order.refresh_from_db()
    assert (payment.status, payment.error_code) == ("failed", "invoice_expired")
    assert order.status == "awaiting_payment"


def test_an_invoice_whose_last_attempt_was_declined_fails_declined(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    fake_alifpay.fail(payment.provider_txn_id, protocol.INSUFFICIENT_FUNDS)
    with at(now + timedelta(minutes=20)):
        assert alifpay_flow.sync_payment(payment.pk) == "failed"
    payment.refresh_from_db()
    assert (payment.status, payment.error_code) == ("failed", "declined")
    assert OrderEvent.objects.filter(order=order, type="payment_failed").exists()


@pytest.mark.parametrize(
    "fields",
    [
        {"payment_amount": 100},  # a capture of another amount
        {"payment_amount": None, "price": 100},  # no payment amount: the invoice price is another amount
        {"id": "00000000-0000-4000-8000-000000000000"},  # another invoice
    ],
)
def test_a_status_that_does_not_match_the_payment_is_never_honoured(
    customer_client: APIClient,
    customer: Customer,
    now: datetime,
    fields: dict[str, Any],
    raised: list[tuple[str, dict[str, Any], str]],
    django_capture_on_commit_callbacks: Any,
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    values: dict[str, Any] = {
        "id": payment.provider_txn_id,
        "price": tiyin(order),
        "payment_status": protocol.SUCCEEDED,
        "payment_id": str(uuid.uuid4()),
        "payment_amount": tiyin(order),
    }
    with django_capture_on_commit_callbacks(execute=True):
        assert alifpay_flow.apply_status(payment.pk, InvoiceStatus(**{**values, **fields})) == "mismatch"
    payment.refresh_from_db()
    assert payment.status == "pending"
    assert [event for event, _, _ in raised] == ["alifpay.status_mismatch"]


# --- the state rule --------------------------------------------------------------------------------------


def test_a_live_invoice_blocks_cancel_switches_and_other_providers(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    invoiced(customer_client, order, now + timedelta(seconds=5))
    with at(now + timedelta(seconds=30)):
        cancelled = customer_client.post(
            f"/api/v1/orders/{order.pk}/cancel/", format="json", HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4())
        )
        switched = customer_client.post(
            f"/api/v1/orders/{order.pk}/pay/",
            {"provider": "click"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        )
        click = prepare(order)
        payme_answer = payme(payme_sandbox.check_perform(ref(order), tiyin(order)))
    assert cancelled.status_code == 409 and cancelled.json()["code"] == "payment_in_progress"
    assert switched.status_code == 409 and switched.json()["code"] == "payment_in_progress"
    assert switched.json()["details"] == {"provider": "alifpay", "order_id": order.pk}
    assert click["error"] != 0
    assert "error" in payme_answer


def test_admin_cancel_leaves_a_live_invoice_pending_and_a_late_capture_is_refunded(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    with at(now + timedelta(seconds=30)):
        services.cancel_order(order.pk, "mijoz so‘radi", admin().pk)
    payment.refresh_from_db()
    assert payment.status == "pending"  # the invoice may still be paid
    fake_alifpay.pay(payment.provider_txn_id)
    assert webhook(order, payment).status_code == 200  # answered 200 whatever the order's state
    with at(now + timedelta(seconds=90)):
        assert sync_messages() == 1
    payment.refresh_from_db()
    assert payment.status == "paid" and payment.error_code == "late_capture"
    refund = Refund.objects.get(payment=payment)
    assert refund.state == "requested" and refund.origin == "late_capture"
    run_refunds(order)
    refund.refresh_from_db()
    payment.refresh_from_db()
    assert refund.state == "succeeded" and payment.status == "refunded"


def test_a_capture_after_the_order_expired_is_a_late_capture_with_an_automatic_refund(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    end = expires(order)
    assert services.expire_reservation(order.pk, at=end + timedelta(minutes=6))
    payment.refresh_from_db()
    assert payment.status == "failed" and payment.error_code == "expired"
    fake_alifpay.pay(payment.provider_txn_id)  # a payment that settled after we gave up on the invoice
    assert webhook(order, payment).status_code == 200
    with at(end + timedelta(minutes=7)):
        assert sync_messages() == 1
    payment.refresh_from_db()
    assert payment.status == "paid" and payment.error_code == "late_capture"
    run_refunds(order)
    assert Refund.objects.get(payment=payment).state == "succeeded"


# --- reversals and refunds -------------------------------------------------------------------------------


def test_a_refund_is_read_then_sent_then_closed(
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
    methods = [name for name, _ in fake_alifpay.calls]
    assert methods.index("get_invoice") < methods.index("refund_invoice")  # never sent blind
    assert OrderEvent.objects.filter(order=order, type="refund_succeeded").count() == 1


def test_a_pending_reversal_stays_submitting_until_the_invoice_shows_reverted(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order, payment = paid_order(customer_client, customer, now, fake={"alifpay": {"refund": "pending"}})
    services.cancel_order(order.pk, "qaytarish", admin().pk)
    refund = Refund.objects.get(payment=payment)
    run_refunds(order)
    refund.refresh_from_db()
    assert refund.state == "submitting" and refund.provider_state["accepted_at"]
    assert sync_messages() == 1
    refund.refresh_from_db()
    assert refund.state == "submitting"  # Alifpay has not finished it
    fake_alifpay.finish_refund(payment.provider_txn_id)
    assert alifpay_flow.sync_payment(payment.pk) == "refunded"
    refund.refresh_from_db()
    payment.refresh_from_db()
    assert refund.state == "succeeded" and payment.status == "refunded"
    assert call_count("refund_invoice") == 1


def test_a_refund_is_not_sent_again_when_the_invoice_is_already_reverted(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order, payment = paid_order(customer_client, customer, now)
    fake_alifpay.FakeAlifpay().refund_invoice(payment.provider_txn_id)  # reverted behind our back (cabinet)
    before = call_count("refund_invoice")
    services.cancel_order(order.pk, "qaytarish", admin().pk)
    run_refunds(order)
    refund = Refund.objects.get(payment=payment)
    payment.refresh_from_db()
    assert refund.state == "succeeded" and payment.status == "refunded"
    assert call_count("refund_invoice") == before


def test_a_lost_refund_answer_is_never_resent_blind_and_reconcile_closes_it(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order, payment = paid_order(customer_client, customer, now, fake={"alifpay": {"refund": "unknown"}})
    services.cancel_order(order.pk, "qaytarish", admin().pk)
    run_refunds(order)
    refund = Refund.objects.get(payment=payment)
    assert refund.state == "submitting" and "accepted_at" not in refund.provider_state
    Order.objects.filter(pk=order.pk).update(metadata={})
    Refund.objects.filter(pk=refund.pk).update(last_attempt_at=timeutils.now() - timedelta(minutes=10))
    alifpay_flow.reconcile()  # the invoice is read first: REVERTED, so nothing is sent
    refund.refresh_from_db()
    payment.refresh_from_db()
    assert refund.state == "succeeded" and payment.status == "refunded"
    assert call_count("refund_invoice") == 1


def test_a_refund_alifpay_refuses_is_checked_against_the_invoice_then_fails_for_staff(
    customer_client: APIClient,
    customer: Customer,
    now: datetime,
    raised: list[tuple[str, dict[str, Any], str]],
) -> None:
    order, payment = paid_order(customer_client, customer, now, fake={"alifpay": {"refund": "rejected"}})
    services.cancel_order(order.pk, "qaytarish", admin().pk)
    run_refunds(order)
    refund = Refund.objects.get(payment=payment)
    assert refund.state == "failed" and refund.error_code == "alifpay_1007"


def test_a_refund_that_alifpay_did_not_process_is_released_and_tried_again(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order, payment = paid_order(customer_client, customer, now, fake={"alifpay": {"refund": "down"}})
    services.cancel_order(order.pk, "qaytarish", admin().pk)
    message = OutboxMessage.objects.get(topic="refund.submit", payload__order_id=order.pk)
    with pytest.raises(Exception, match="did not answer"):
        tasks.handle_refund_submit(message)
    refund = Refund.objects.get(payment=payment)
    assert refund.state == "requested"
    Order.objects.filter(pk=order.pk).update(metadata={})
    tasks.handle_refund_submit(message)
    refund.refresh_from_db()
    assert refund.state == "succeeded"


def test_a_reversal_of_a_paid_payment_that_we_did_not_ask_for_is_alerted(
    customer_client: APIClient,
    customer: Customer,
    now: datetime,
    raised: list[tuple[str, dict[str, Any], str]],
    django_capture_on_commit_callbacks: Any,
) -> None:
    order, payment = paid_order(customer_client, customer, now)
    fake_alifpay.FakeAlifpay().refund_invoice(payment.provider_txn_id)  # Alifpay reverted it by itself
    with django_capture_on_commit_callbacks(execute=True):
        alifpay_flow.reconcile()
    payment.refresh_from_db()
    assert payment.status == "paid"  # left for staff
    assert [event for event, _, _ in raised] == ["alifpay.reverted_after_paid"]
    assert not Refund.objects.filter(payment=payment).exists()


# --- reconcile -------------------------------------------------------------------------------------------


def test_reconcile_finds_a_capture_whose_webhooks_were_all_lost(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    fake_alifpay.pay(payment.provider_txn_id)
    assert alifpay_flow.reconcile()["payments"] == 1
    payment.refresh_from_db()
    assert payment.status == "paid"


def test_reconcile_finds_a_capture_on_a_payment_we_already_failed(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    with at(now + timedelta(minutes=20)):
        assert alifpay_flow.sync_payment(payment.pk) == "failed"
    assert alifpay_flow.reconcile()["payments"] == 0  # final: nothing paid, the invoice is over
    Payment.objects.filter(pk=payment.pk).update(
        provider_state={**payment.provider_state, "final_checked": False}
    )
    fake_alifpay.pay(payment.provider_txn_id)  # it settled after all
    assert alifpay_flow.reconcile()["payments"] == 1
    payment.refresh_from_db()
    assert payment.status == "paid" and payment.error_code == "late_capture"


def test_the_beat_task_runs_the_reconcile(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = alifpay_order(customer, now)
    payment = invoiced(customer_client, order, now + timedelta(seconds=5))
    fake_alifpay.pay(payment.provider_txn_id)
    assert tasks.reconcile_alifpay() == {"payments": 1, "refunds": 0}


# --- one invoice per payment, whatever the number of taps ------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_two_taps_at_once_create_exactly_one_invoice(
    customer: Customer, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_policies()
    order = alifpay_order(customer, timeutils.now())
    inside = threading.Event()
    release = threading.Event()
    original = fake_alifpay.FakeAlifpay.create_invoice

    def slow(self: fake_alifpay.FakeAlifpay, **kwargs: Any) -> Any:
        inside.set()
        release.wait(10)  # the first tap is "talking to Alifpay" while the second one arrives
        return original(self, **kwargs)

    monkeypatch.setattr(fake_alifpay.FakeAlifpay, "create_invoice", slow)
    return_url = "https://glowderma.test/pay/return?order_id=1"
    failures: list[BaseException] = []

    def tap() -> None:
        try:
            alifpay_flow.prepare_invoice(order.pk, return_url=return_url)
        except BaseException as exc:  # noqa: BLE001 - asserted below
            failures.append(exc)
        finally:
            connection.close()

    first = threading.Thread(target=tap)
    first.start()
    assert inside.wait(10)
    second = threading.Thread(target=tap)
    second.start()
    second.join(10)  # the second tap finds the advisory lock busy and leaves what is stored alone
    assert not second.is_alive()
    release.set()
    first.join(10)
    assert not first.is_alive() and failures == []
    assert call_count("create_invoice") == 1
    payments = list(Payment.objects.filter(order=order))
    assert len(payments) == 1 and payments[0].provider_txn_id
    # a third tap now only finds the stored link
    alifpay_flow.prepare_invoice(order.pk, return_url=return_url)
    assert call_count("create_invoice") == 1


@pytest.mark.django_db(transaction=True)
def test_pay_taps_racing_over_http_never_create_two_invoices(
    customer_client: APIClient, customer: Customer
) -> None:
    seed_policies()
    order = alifpay_order(customer, timeutils.now())
    answers: list[int] = []
    start = threading.Event()

    def tap() -> None:
        try:
            start.wait(10)
            answers.append(pay(customer_client, order).status_code)
        finally:
            connection.close()

    threads: list[threading.Thread] = [threading.Thread(target=tap) for _ in range(2)]
    for thread in threads:
        thread.start()
    start.set()
    for thread in threads:
        thread.join(20)
    assert sorted(answers)[0] == 200 and set(answers) <= {200, 503}, answers
    assert call_count("create_invoice") == 1
    assert Payment.objects.filter(order=order).exclude(provider_txn_id="").count() == 1


# --- every list knows Alifpay ----------------------------------------------------------------------------


def test_the_pay_error_is_a_catalogued_contract_code(
    customer_client: APIClient, customer: Customer, now: datetime
) -> None:
    order = place(customer, [(product(price=100), 1)], fulfilment="pickup", provider=ALIFPAY, when=now)
    with at(now + timedelta(seconds=5)):
        answers = {
            language: pay(customer_client, order, HTTP_ACCEPT_LANGUAGE=language).json()["message"]
            for language in ("uz", "ru", "en")
        }
    assert len(set(answers.values())) == 3 and "Alifpay" in answers["en"]
