"""The live Alifpay adapter and its protocol helpers (docs/integrations/alifpay.md): the requests it sends,
the answers it reads and every failure mapping. No test reaches the network."""

import json
import logging

import httpx
import pytest

from glowderma.integrations import httpclient
from glowderma.integrations.alifpay import protocol
from glowderma.integrations.alifpay.live import LiveAlifpay
from glowderma.integrations.alifpay.ports import (
    AlifpayNotProcessed,
    AlifpayRejected,
    AlifpayUnavailable,
    Invoice,
)

from .live_fixtures import Script, connect_error, load, read_timeout, reply

BASE = "https://api.example.uz/v2"
TOKEN = "tok-0123456789abcdef"  # noqa: S105 - a test value
INVOICE_ID = "3f2b8c1e-6d4a-4b7e-9c11-0a1b2c3d4e5f"
URL = "https://glowderma.uz/pay/return?order_id=41"
HOOK = "https://api.glowderma.uz/api/v1/webhooks/alifpay/?ref=abc"
INVOICE_PATH = f"/v2{protocol.PATH_INVOICE}"
GET_PATH = f"/v2{protocol.PATH_GET_INVOICE}"
REFUND_PATH = f"/v2{protocol.PATH_REFUND_INVOICE}"


@pytest.fixture(autouse=True)
def fast_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpclient, "RETRY_BACKOFF_SECONDS", 0)


def alifpay(script: Script) -> LiveAlifpay:
    return LiveAlifpay(base_url=f"{BASE}/", token=TOKEN, transport=script.transport)


def create(adapter: LiveAlifpay, **overrides: object) -> Invoice:
    params: dict[str, object] = {
        "amount_tiyin": 25_000_000,
        "title": "Glow Derma #41",
        "redirect_url": URL,
        "cancel_url": URL,
        "webhook_url": HOOK,
        "timeout": 900,
    }
    params.update(overrides)
    return adapter.create_invoice(**params)  # type: ignore[arg-type]


# --- protocol --------------------------------------------------------------------------------------------


def test_amounts_are_tiyin_and_compared_exactly() -> None:
    assert protocol.to_tiyin(250_000) == 25_000_000
    assert protocol.matches_som(25_000_000, 250_000)
    assert not protocol.matches_som(25_000_001, 250_000)  # one tiyin off
    assert not protocol.matches_som(250_000, 250_000)  # so'm sent as tiyin
    assert not protocol.matches_som(True, 1)
    for bad in (0, -5, True, 1.5):
        with pytest.raises(ValueError):
            protocol.to_tiyin(bad)  # type: ignore[arg-type]


def test_the_charge_limits_are_the_documented_ones() -> None:
    assert protocol.amount_in_range(50_000) and protocol.amount_in_range(20_000_000_000)
    assert not protocol.amount_in_range(49_999) and not protocol.amount_in_range(20_000_000_001)
    assert not protocol.amount_in_range(True) and not protocol.amount_in_range("50000")
    assert protocol.som_in_range(500) and not protocol.som_in_range(499)
    assert protocol.som_in_range(200_000_000) and not protocol.som_in_range(200_000_001)


def test_the_signature_vector_verifies() -> None:
    vector = load("alifpay", "signature_vector")
    body = vector["body"].encode()
    assert protocol.sign(vector["secret"], body) == vector["signature"]
    assert protocol.verify(vector["secret"], body, vector["signature"])


def test_a_signature_over_another_body_or_key_or_none_never_verifies() -> None:
    vector = load("alifpay", "signature_vector")
    body = vector["body"].encode()
    assert not protocol.verify(vector["secret"], body + b" ", vector["signature"])  # the raw bytes matter
    assert not protocol.verify("another-secret", body, vector["signature"])
    assert not protocol.verify(vector["secret"], body, None)
    assert not protocol.verify(vector["secret"], body, "")
    assert not protocol.verify("", body, protocol.sign("", body))  # an empty key is never accepted
    assert not protocol.verify(vector["secret"], body, "é" * 4)  # non-ASCII header: false, not an exception


def test_sign_returns_text_not_bytes() -> None:
    assert isinstance(protocol.sign("k", b"{}"), str)


def test_payment_status_sets_cover_every_documented_status() -> None:
    documented = {
        "SUCCEEDED", "REVERTED", "PENDING_REVERSAL", "PENDING", "OTP_REQUIRED", "HELD",
        "INSUFFICIENT_FUNDS", "INVALID_CARD", "BLOCKED_CARD", "EXPIRED_CARD", "PIN_TRIES_EXCEEDED",
        "SMS_NOTIFICATION_IS_OFF", "INCORRECT_OTP", "EXPIRED_OTP", "DECLINED", "UNKNOWN_ERROR",
        "QR_EXPIRED", "CREDIT_RESTRICTED_BY_CLIENT",
    }  # fmt: skip
    assert protocol.PAYMENT_STATUSES == documented
    assert not protocol.FAILED_STATUSES & protocol.IN_PROGRESS_STATUSES
    assert protocol.SUCCEEDED not in protocol.FAILED_STATUSES | protocol.REVERSAL_STATUSES


def test_checkout_url_is_the_invoice_query_on_the_checkout_host() -> None:
    assert protocol.checkout_url("https://checkout.alifpay.uz/", INVOICE_ID) == (
        f"https://checkout.alifpay.uz/?invoice={INVOICE_ID}"
    )


def test_only_https_urls_are_accepted() -> None:
    assert protocol.https_url("https://glowderma.uz/x?y=1")
    assert not protocol.https_url("http://glowderma.uz/x")
    assert not protocol.https_url("https://user:pw@glowderma.uz/")
    assert not protocol.https_url("https:///x")
    assert not protocol.https_url(None)


def test_webhook_fields_read_both_shapes_and_drop_everything_else() -> None:
    invoice_shape = {
        "id": INVOICE_ID,
        "price": 25_000_000,
        "payment": {"id": "p-1", "amount": 25_000_000, "status": "SUCCEEDED", "pan": "8600123412341234"},
        "phone": "+998901234567",
        "receipt": {"fiscal": "x"},
    }
    assert protocol.webhook_fields(invoice_shape) == {
        "invoice_id": INVOICE_ID,
        "invoice_price": "25000000",
        "payment_id": "p-1",
        "payment_status": "SUCCEEDED",
        "payment_amount": "25000000",
    }
    payment_shape = {
        "id": "p-1",
        "invoice_id": INVOICE_ID,
        "amount": 25_000_000,
        "status": "DECLINED",
        "card_number": "8600123412341234",
    }
    assert protocol.webhook_fields(payment_shape) == {
        "invoice_id": INVOICE_ID,
        "payment_id": "p-1",
        "payment_status": "DECLINED",
        "payment_amount": "25000000",
    }
    assert protocol.webhook_fields({"id": INVOICE_ID, "price": 5, "payment": None}) == {
        "invoice_id": INVOICE_ID,
        "invoice_price": "5",
    }
    assert protocol.webhook_fields(["not", "an", "object"]) == {}
    assert protocol.webhook_fields({"payment": {"status": True, "amount": False}}) == {}


def test_the_error_envelope_is_read_with_strict_codes() -> None:
    assert protocol.error_envelope({"id": INVOICE_ID}) is None
    assert protocol.error_envelope({"error": None}) is None
    assert protocol.error_envelope({"error": {"code": 1005, "message": "bad"}}) == (1005, "bad")
    assert protocol.error_envelope({"error": {"code": "1003", "message": None}}) == (1003, "")
    assert protocol.error_envelope({"error": {"code": "²", "message": "x"}}) == (None, "x")
    assert protocol.error_envelope({"error": "boom"}) == (None, "boom")
    assert protocol.error_envelope([]) is None


# --- create_invoice --------------------------------------------------------------------------------------


def test_create_sends_one_line_at_the_order_total_with_the_token_header() -> None:
    script = Script().on("POST", INVOICE_PATH, reply("alifpay", "invoice_ok"))
    invoice = create(alifpay(script))
    assert invoice.id == INVOICE_ID
    assert invoice.timeout == 900
    assert invoice.created_at is not None
    (request,) = script.requests
    assert str(request.url) == f"{BASE}{protocol.PATH_INVOICE}"
    assert request.headers["Token"] == TOKEN
    assert json.loads(request.content) == {
        "items": [{"name": "Glow Derma #41", "amount": 1, "price": 25_000_000}],
        "redirect_url": URL,
        "cancel_url": URL,
        "webhook_url": HOOK,
        "timeout": 900,
        "receipt": False,
        "meta": {},
    }


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"amount_tiyin": 49_999}, "amount_out_of_range"),
        ({"amount_tiyin": 20_000_000_001}, "amount_out_of_range"),
        ({"redirect_url": "http://glowderma.uz/x"}, "invalid_url"),
        ({"cancel_url": "ftp://glowderma.uz/x"}, "invalid_url"),
        ({"webhook_url": "http://api.glowderma.uz/hook"}, "invalid_url"),
        ({"title": "  "}, "invalid_request"),
        ({"timeout": 0}, "invalid_request"),
    ],
)
def test_an_invoice_we_know_Alifpay_would_refuse_is_never_sent(
    overrides: dict[str, object], code: str
) -> None:
    script = Script()
    with pytest.raises(AlifpayRejected) as refused:
        create(alifpay(script), **overrides)
    assert refused.value.code == code
    assert script.requests == []


def test_an_answer_without_an_invoice_id_is_unavailable() -> None:
    body = load("alifpay", "invoice_ok")
    body["id"] = "not-a-uuid"
    script = Script().on("POST", INVOICE_PATH, httpx.Response(200, json=body))
    with pytest.raises(AlifpayUnavailable):
        create(alifpay(script))


# --- the HTTP-200 error envelope --------------------------------------------------------------------------


def test_http_200_with_an_unauthorized_envelope_is_a_rejection_never_a_success(
    caplog: pytest.LogCaptureFixture,
) -> None:
    script = Script().on("POST", INVOICE_PATH, reply("alifpay", "error_1002"))  # HTTP 200
    with caplog.at_level(logging.INFO), pytest.raises(AlifpayRejected) as refused:
        create(alifpay(script))
    assert refused.value.code == "1002"
    assert "alifpay.auth_failed" in caplog.text
    assert TOKEN not in caplog.text


def test_http_200_with_an_internal_error_envelope_is_unavailable_and_sent() -> None:
    script = Script().on("POST", INVOICE_PATH, reply("alifpay", "error_1003"))
    with pytest.raises(AlifpayUnavailable) as failure:
        create(alifpay(script))
    assert failure.value.sent
    assert not isinstance(failure.value, AlifpayNotProcessed)
    assert len(script.requests) == 1  # never resent


def test_not_found_is_retryable_not_a_refusal() -> None:
    body = {"error": {"code": 1004, "message": "not found"}}
    script = Script().on("POST", GET_PATH, httpx.Response(200, json=body))
    with pytest.raises(AlifpayUnavailable):
        alifpay(script).get_invoice(INVOICE_ID)


@pytest.mark.parametrize("code", [1001, 1005, 1007, 1105, 4242])
def test_other_error_codes_are_rejections_with_alifpays_code(code: int) -> None:
    script = Script().on(
        "POST", INVOICE_PATH, httpx.Response(200, json={"error": {"code": code, "message": "no"}})
    )
    with pytest.raises(AlifpayRejected) as refused:
        create(alifpay(script))
    assert refused.value.code == str(code)


def test_an_error_envelope_without_a_readable_code_is_unavailable() -> None:
    script = Script().on("POST", INVOICE_PATH, httpx.Response(200, json={"error": {"message": "?"}}))
    with pytest.raises(AlifpayUnavailable):
        create(alifpay(script))


def test_the_message_of_a_rejection_has_its_digit_runs_masked() -> None:
    body = {"error": {"code": 1005, "message": "card 8600123412341234 refused"}}
    script = Script().on("POST", INVOICE_PATH, httpx.Response(200, json=body))
    with pytest.raises(AlifpayRejected) as refused:
        create(alifpay(script))
    assert "8600123412341234" not in refused.value.message


@pytest.mark.parametrize(
    ("responder", "error"),
    [
        (connect_error, AlifpayNotProcessed),
        (httpx.Response(429), AlifpayNotProcessed),
        (httpx.Response(401), AlifpayNotProcessed),
        (httpx.Response(403), AlifpayNotProcessed),
        (httpx.Response(302, headers={"Location": "https://elsewhere/"}), AlifpayNotProcessed),
        (read_timeout, AlifpayUnavailable),
        (httpx.Response(502), AlifpayUnavailable),
        (httpx.Response(200, content=b"not json"), AlifpayUnavailable),
        (httpx.Response(200, json={}), AlifpayUnavailable),
        (httpx.Response(400, json={}), AlifpayRejected),
    ],
)
def test_failures_are_typed(responder: object, error: type[Exception]) -> None:
    script = Script().on("POST", INVOICE_PATH, responder)  # type: ignore[arg-type]
    with pytest.raises(error):
        create(alifpay(script))


def test_a_read_timeout_is_never_resent() -> None:
    script = Script().on("POST", INVOICE_PATH, read_timeout)
    with pytest.raises(AlifpayUnavailable) as failure:
        create(alifpay(script))
    assert failure.value.sent
    assert len(script.requests) == 1


def test_a_connect_error_proves_nothing_was_sent() -> None:
    script = Script().on("POST", INVOICE_PATH, connect_error)
    with pytest.raises(AlifpayNotProcessed) as failure:
        create(alifpay(script))
    assert not failure.value.sent


def test_auth_status_codes_are_logged_without_the_token(caplog: pytest.LogCaptureFixture) -> None:
    script = Script().on("POST", INVOICE_PATH, httpx.Response(403))
    with caplog.at_level(logging.INFO), pytest.raises(AlifpayNotProcessed):
        create(alifpay(script))
    assert "alifpay.auth_failed" in caplog.text
    assert TOKEN not in caplog.text


# --- getInvoice and refundInvoice ------------------------------------------------------------------------


def test_get_invoice_reads_the_price_and_the_payment() -> None:
    script = Script().on("POST", GET_PATH, reply("alifpay", "get_succeeded"))
    status = alifpay(script).get_invoice(INVOICE_ID)
    assert status.price == 25_000_000
    assert status.payment_status == protocol.SUCCEEDED
    assert status.payment_amount == 25_000_000
    assert status.payment_id == "7e8f9a0b-1c2d-4e3f-8a4b-5c6d7e8f9a0b"
    assert json.loads(script.requests[0].content) == {"id": INVOICE_ID}
    assert script.requests[0].headers["Token"] == TOKEN


@pytest.mark.parametrize(
    ("fixture", "payment_status"),
    [
        ("get_pending", protocol.OTP_REQUIRED),
        ("get_reverted", protocol.REVERTED),
        ("get_unpaid", None),
    ],
)
def test_get_invoice_reports_every_payment_state(fixture: str, payment_status: str | None) -> None:
    script = Script().on("POST", GET_PATH, reply("alifpay", fixture))
    status = alifpay(script).get_invoice(INVOICE_ID)
    assert status.payment_status == payment_status
    assert status.price == 25_000_000
    if payment_status is None:
        assert status.payment_id is None and status.payment_amount is None


def test_an_answer_for_another_invoice_is_not_trusted() -> None:
    body = load("alifpay", "get_succeeded")
    body["id"] = "00000000-0000-4000-8000-000000000000"
    script = Script().on("POST", GET_PATH, httpx.Response(200, json=body))
    with pytest.raises(AlifpayUnavailable):
        alifpay(script).get_invoice(INVOICE_ID)


@pytest.mark.parametrize(
    "patch",
    [{"price": "25000000"}, {"payment": "SUCCEEDED"}, {"payment": {"id": "p", "amount": 5}}, {"price": None}],
)
def test_an_invoice_answer_we_cannot_read_is_unknown_not_a_state(patch: dict[str, object]) -> None:
    body = load("alifpay", "get_succeeded")
    body.update(patch)
    script = Script().on("POST", GET_PATH, httpx.Response(200, json=body))
    with pytest.raises(AlifpayUnavailable):
        alifpay(script).get_invoice(INVOICE_ID)


def test_an_unknown_payment_status_is_passed_on_but_is_never_the_paid_status() -> None:
    body = load("alifpay", "get_succeeded")
    body["payment"]["status"] = "SOMETHING_NEW"
    script = Script().on("POST", GET_PATH, httpx.Response(200, json=body))
    status = alifpay(script).get_invoice(INVOICE_ID)
    assert status.payment_status == "SOMETHING_NEW"
    assert status.payment_status not in protocol.PAYMENT_STATUSES


def test_refund_invoice_posts_the_id_only_and_reads_the_reversal() -> None:
    script = Script().on("POST", REFUND_PATH, reply("alifpay", "refund_ok"))
    status = alifpay(script).refund_invoice(INVOICE_ID)
    assert status.payment_status == protocol.PENDING_REVERSAL
    assert json.loads(script.requests[0].content) == {"id": INVOICE_ID}  # full refunds only: no amount


def test_a_refund_whose_answer_is_lost_is_never_resent() -> None:
    script = Script().on("POST", REFUND_PATH, read_timeout)
    with pytest.raises(AlifpayUnavailable) as failure:
        alifpay(script).refund_invoice(INVOICE_ID)
    assert failure.value.sent
    assert len(script.requests) == 1


def test_calls_with_an_id_that_is_not_a_uuid_never_leave() -> None:
    script = Script()
    with pytest.raises(AlifpayRejected):
        alifpay(script).get_invoice("12")
    with pytest.raises(AlifpayRejected):
        alifpay(script).refund_invoice("12")
    assert script.requests == []


def test_is_configured_needs_an_https_base_and_the_token() -> None:
    assert alifpay(Script()).is_configured()
    assert not LiveAlifpay(base_url="http://x", token=TOKEN).is_configured()  # noqa: S106
    assert not LiveAlifpay(base_url=BASE, token="  ").is_configured()  # noqa: S106
