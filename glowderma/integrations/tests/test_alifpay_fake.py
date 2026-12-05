"""The fake Alifpay, the registry, the readiness probe and the sandbox webhook builders
(docs/integrations/alifpay.md)."""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from django.test import override_settings

from glowderma.integrations import readiness as probe_module
from glowderma.integrations.alifpay import fake, protocol, sandbox
from glowderma.integrations.alifpay.fake import FakeAlifpay
from glowderma.integrations.alifpay.live import LiveAlifpay
from glowderma.integrations.alifpay.ports import (
    AlifpayNotProcessed,
    AlifpayRejected,
    AlifpayUnavailable,
)
from glowderma.integrations.alifpay.registry import get_alifpay

URL = "https://glowderma.uz/pay/return?order_id=41"
HOOK = "https://api.glowderma.uz/api/v1/webhooks/alifpay/?ref=abc"


@pytest.fixture(autouse=True)
def clean_fake() -> Iterator[None]:
    fake.reset()
    yield
    fake.reset()


def create(adapter: FakeAlifpay, amount: int = 25_000_000) -> str:
    return adapter.create_invoice(
        amount_tiyin=amount,
        title="Glow Derma #41",
        redirect_url=URL,
        cancel_url=URL,
        webhook_url=HOOK,
        timeout=900,
    ).id


# --- the fake --------------------------------------------------------------------------------------------


def test_a_created_invoice_has_no_payment_until_the_payer_pays() -> None:
    adapter = FakeAlifpay()
    invoice_id = create(adapter)
    assert protocol.is_uuid(invoice_id)
    status = adapter.get_invoice(invoice_id)
    assert (status.price, status.payment_status, status.payment_id) == (25_000_000, None, None)
    fake.pay(invoice_id)
    status = adapter.get_invoice(invoice_id)
    assert status.payment_status == protocol.SUCCEEDED
    assert status.payment_amount == 25_000_000
    assert fake.calls == [
        ("create_invoice", "Glow Derma #41"),
        ("get_invoice", invoice_id),
        ("get_invoice", invoice_id),
    ]


def test_the_invoice_state_is_shared_through_the_cache_not_the_instance() -> None:
    invoice_id = create(FakeAlifpay())
    fake.pay(invoice_id)
    assert FakeAlifpay().get_invoice(invoice_id).payment_status == protocol.SUCCEEDED  # another "process"


def test_a_failed_attempt_leaves_the_invoice_payable() -> None:
    adapter = FakeAlifpay()
    invoice_id = create(adapter)
    fake.fail(invoice_id, protocol.INSUFFICIENT_FUNDS)
    assert adapter.get_invoice(invoice_id).payment_status == protocol.INSUFFICIENT_FUNDS
    fake.pay(invoice_id)  # the payer tries another card
    assert adapter.get_invoice(invoice_id).payment_status == protocol.SUCCEEDED
    fake.fail(invoice_id)  # a paid invoice is never failed afterwards
    assert adapter.get_invoice(invoice_id).payment_status == protocol.SUCCEEDED


def test_fail_takes_failure_statuses_only() -> None:
    invoice_id = create(FakeAlifpay())
    with pytest.raises(ValueError):
        fake.fail(invoice_id, protocol.SUCCEEDED)


def test_an_expired_invoice_takes_no_payment_but_keeps_one_it_has() -> None:
    adapter = FakeAlifpay()
    unpaid = create(adapter)
    fake.expire(unpaid)
    fake.pay(unpaid)
    assert adapter.get_invoice(unpaid).payment_status is None
    paid = create(adapter)
    fake.pay(paid)
    fake.expire(paid)
    assert adapter.get_invoice(paid).payment_status == protocol.SUCCEEDED


def test_an_unknown_invoice_is_not_found_and_retryable() -> None:
    with pytest.raises(AlifpayUnavailable):
        FakeAlifpay().get_invoice("00000000-0000-4000-8000-000000000000")


def test_an_amount_outside_the_charge_limits_is_refused() -> None:
    with pytest.raises(AlifpayRejected) as refused:
        create(FakeAlifpay(), amount=49_999)
    assert refused.value.code == "amount_out_of_range"


@pytest.mark.parametrize(
    ("scenario", "error"),
    [
        ({"create": "down"}, AlifpayNotProcessed),
        ({"create": "rejected"}, AlifpayRejected),
        ({"create": "unknown"}, AlifpayUnavailable),
    ],
)
def test_create_scenarios(scenario: dict[str, str], error: type[Exception]) -> None:
    with pytest.raises(error):
        create(FakeAlifpay(scenario))


def test_a_lost_create_answer_still_leaves_the_invoice_behind() -> None:
    with pytest.raises(AlifpayUnavailable):
        create(FakeAlifpay({"create": "unknown"}))
    # the orphan exists at "Alifpay" although nobody holds its id: nothing is resent, the next tap makes a
    # new invoice
    assert len(fake._keys) == 1


def test_the_status_scenarios() -> None:
    invoice_id = create(FakeAlifpay())
    with pytest.raises(AlifpayUnavailable):
        FakeAlifpay({"status": "down"}).get_invoice(invoice_id)
    forced = FakeAlifpay({"status": "SUCCEEDED"}).get_invoice(invoice_id)
    assert forced.payment_status == protocol.SUCCEEDED and forced.payment_amount == forced.price
    assert FakeAlifpay({"status": "DECLINED"}).get_invoice(invoice_id).payment_status == "DECLINED"
    assert FakeAlifpay().get_invoice(invoice_id).payment_status is None  # the forced status changed nothing


def test_a_refund_reverts_a_succeeded_payment_at_once() -> None:
    adapter = FakeAlifpay()
    invoice_id = create(adapter)
    fake.pay(invoice_id)
    assert adapter.refund_invoice(invoice_id).payment_status == protocol.REVERTED
    assert adapter.get_invoice(invoice_id).payment_status == protocol.REVERTED
    with pytest.raises(AlifpayRejected):  # a second refund of the same payment
        adapter.refund_invoice(invoice_id)


def test_a_pending_refund_stays_in_reversal_until_finished() -> None:
    adapter = FakeAlifpay({"refund": "pending"})
    invoice_id = create(adapter)
    fake.pay(invoice_id)
    assert adapter.refund_invoice(invoice_id).payment_status == protocol.PENDING_REVERSAL
    fake.pay(invoice_id)  # a payment in reversal is not payable again
    assert adapter.get_invoice(invoice_id).payment_status == protocol.PENDING_REVERSAL
    fake.finish_refund(invoice_id)
    assert adapter.get_invoice(invoice_id).payment_status == protocol.REVERTED


def test_only_a_succeeded_payment_can_be_refunded() -> None:
    adapter = FakeAlifpay()
    invoice_id = create(adapter)
    with pytest.raises(AlifpayRejected):
        adapter.refund_invoice(invoice_id)
    fake.fail(invoice_id)
    with pytest.raises(AlifpayRejected):
        adapter.refund_invoice(invoice_id)


@pytest.mark.parametrize(
    ("outcome", "error"),
    [("down", AlifpayNotProcessed), ("rejected", AlifpayRejected), ("unknown", AlifpayUnavailable)],
)
def test_refund_scenarios(outcome: str, error: type[Exception]) -> None:
    invoice_id = create(FakeAlifpay())
    fake.pay(invoice_id)
    with pytest.raises(error):
        FakeAlifpay({"refund": outcome}).refund_invoice(invoice_id)
    if outcome == "unknown":  # applied, then the answer was lost
        assert FakeAlifpay().get_invoice(invoice_id).payment_status == protocol.REVERTED


def test_calls_are_recorded_only_under_the_local_and_test_settings() -> None:
    with override_settings(DEV_FEATURES_ALLOWED=False):
        create(FakeAlifpay())
    assert fake.calls == []


# --- registry and readiness ------------------------------------------------------------------------------


def test_the_registry_follows_alifpay_mode_and_ignores_integrations_mode() -> None:
    with override_settings(ALIFPAY_MODE="fake", INTEGRATIONS_MODE="live"):
        adapter = get_alifpay({"create": "down"})
        assert isinstance(adapter, FakeAlifpay) and adapter.scenario == {"create": "down"}
    with override_settings(
        ALIFPAY_MODE="live", INTEGRATIONS_MODE="fake", ALIFPAY_API_BASE_URL="https://api.example.uz/v2/"
    ):
        live = get_alifpay({"create": "down"})
        assert isinstance(live, LiveAlifpay) and live.base_url == "https://api.example.uz/v2"
    with override_settings(ALIFPAY_MODE="sandbox"), pytest.raises(ValueError):
        get_alifpay()


def test_alifpay_mode_defaults_to_fake_in_the_test_settings() -> None:
    from django.conf import settings

    assert settings.ALIFPAY_MODE == "fake"
    assert 600 <= settings.ALIFPAY_INVOICE_TIMEOUT_SECS <= 1800


def test_readiness_probes_a_live_alifpay_by_its_token_and_https_base() -> None:
    assert "alifpay" in probe_module.BUILDERS
    live = {"ALIFPAY_MODE": "live", "ALIFPAY_API_BASE_URL": "https://api.example.uz/v2"}
    with override_settings(**live, ALIFPAY_TOKEN=""):
        assert probe_module.adapter_configured("alifpay") is False
    with override_settings(**live, ALIFPAY_TOKEN="tok"):  # noqa: S106
        assert probe_module.adapter_configured("alifpay") is True
    with override_settings(
        ALIFPAY_MODE="live",
        ALIFPAY_API_BASE_URL="http://api.example.uz/v2",
        ALIFPAY_TOKEN="t",  # noqa: S106
    ):
        assert probe_module.adapter_configured("alifpay") is False


# --- sandbox builders ------------------------------------------------------------------------------------


def test_a_signed_webhook_verifies_over_its_raw_bytes() -> None:
    body = sandbox.invoice_body(invoice_id="3f2b8c1e-6d4a-4b7e-9c11-0a1b2c3d4e5f", price=5, payment_id="p-1")
    raw, headers = sandbox.signed(body, "secret-key")
    assert json.loads(raw) == body
    assert protocol.verify("secret-key", raw, headers["Signature"])
    assert not protocol.verify("secret-key", raw + b"\n", headers["Signature"])
    assert not protocol.verify("other", raw, headers["Signature"])


def test_the_builders_make_both_documented_shapes() -> None:
    invoice = sandbox.invoice_body(
        invoice_id="i", price=100, payment_id="p", status="DECLINED", pan="86001234"
    )
    assert invoice["payment"] == {"id": "p", "amount": 100, "status": "DECLINED"}
    assert invoice["pan"] == "86001234"  # extras ride along so a test can prove they are dropped
    assert sandbox.invoice_body(invoice_id="i", price=100)["payment"] is None
    payment = sandbox.payment_body(invoice_id="i", payment_id="p", amount=100)
    assert protocol.webhook_fields(payment) == {
        "invoice_id": "i",
        "payment_id": "p",
        "payment_status": "SUCCEEDED",
        "payment_amount": "100",
    }
