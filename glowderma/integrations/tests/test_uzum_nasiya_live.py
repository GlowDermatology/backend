"""The live Uzum Nasiya adapter and its protocol helpers (Uzum Nasiya Partner API 1.0.2): the requests it
sends, the answers it reads and every failure mapping. No test reaches the network."""

import json
import logging
from decimal import Decimal

import httpx
import pytest

from glowderma.integrations import httpclient
from glowderma.integrations.uzum_nasiya import protocol
from glowderma.integrations.uzum_nasiya.live import LiveUzumNasiya
from glowderma.integrations.uzum_nasiya.ports import (
    BUYER_NEEDS_REGISTRATION,
    BUYER_REFUSED,
    BUYER_VERIFIED,
    CalcLine,
    ContractLine,
    NasiyaNotProcessed,
    NasiyaRejected,
    NasiyaUnavailable,
    NasiyaUnexpectedAnswer,
)

from .live_fixtures import Script, connect_error, load, read_timeout, reply

BASE = "https://nasiya.example.uz"
TOKEN = "nasiya-token-0123456789abcdef"  # noqa: S105 - a test value
PHONE = "+998901234567"
BUYER_ID = 55102
CONTRACT_ID = 880021
RETURN_URL = "https://glowderma.uz/pay/return?order_id=41"
CATEGORY = 7
UNIT = 3


@pytest.fixture(autouse=True)
def fast_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpclient, "RETRY_BACKOFF_SECONDS", 0)


def nasiya(script: Script) -> LiveUzumNasiya:
    return LiveUzumNasiya(
        base_url=f"{BASE}/", token=TOKEN, category_id=CATEGORY, unit_id=UNIT, transport=script.transport
    )


def lines() -> list[ContractLine]:
    return [
        ContractLine(name="Serum", price=250_000, amount=2, product_id=11),
        ContractLine(name="Cream", price=90_000, amount=1, imei="123456789012345"),
    ]


def create(adapter: LiveUzumNasiya, **overrides: object) -> object:
    params: dict[str, object] = {
        "buyer_id": BUYER_ID,
        "tariff": "3 Default",
        "ext_order_id": "gd-41-ab12cd",
        "lines": lines(),
        "callback_url": RETURN_URL,
    }
    params.update(overrides)
    return adapter.create_contract(**params)  # type: ignore[arg-type]


# --- protocol: phones, prices, statuses -------------------------------------------------------------------


def test_a_phone_becomes_an_integer_for_check_status_and_text_for_sms() -> None:
    assert protocol.phone_to_int(PHONE) == 998901234567
    assert protocol.phone_to_str(PHONE) == "998901234567"
    assert isinstance(protocol.phone_to_int(PHONE), int)


@pytest.mark.parametrize(
    "bad",
    ["998901234567", "+99890123456", "+9989012345678", "+1 555 0100", " +998901234567", "+998 90 123", ""],
)
def test_anything_but_our_e164_phone_is_refused(bad: str) -> None:
    assert not protocol.is_uz_phone(bad)
    with pytest.raises(ValueError):
        protocol.phone_to_int(bad)
    with pytest.raises(ValueError):
        protocol.phone_to_str(bad)


def test_a_price_goes_on_the_wire_as_whole_som() -> None:
    assert protocol.to_wire_price(250_000) == 250_000
    for bad in (0, -1, True, 1.5):
        with pytest.raises(ValueError):
            protocol.to_wire_price(bad)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("status", "category"),
    [
        (4, BUYER_VERIFIED),
        *((s, BUYER_NEEDS_REGISTRATION) for s in (0, 1, 2, 5, 10, 11, 12)),
        *((s, BUYER_REFUSED) for s in (8, 9, 13, 14, 403)),
        (7, BUYER_REFUSED),  # undocumented: never verified
        (-1, BUYER_REFUSED),
    ],
)
def test_buyer_statuses_are_classified(status: int, category: str) -> None:
    assert protocol.classify_buyer_status(status) == category


def test_every_response_code_is_retryable_or_definitive_never_both() -> None:
    assert protocol.RETRYABLE_CODES == {1000, 6001}
    assert protocol.DEFINITIVE_CODES == {4004, 4005, 4009, 4010, 5003, 5005}
    assert not protocol.RETRYABLE_CODES & protocol.DEFINITIVE_CODES


def test_the_envelope_is_read_with_strict_codes() -> None:
    assert protocol.read_envelope([]) is None
    ok = protocol.read_envelope({"status": "success", "data": {"x": 1}})
    assert ok is not None and ok.response_code is None and ok.code_readable and ok.data == {"x": 1}
    error = protocol.read_envelope(load("uzum_nasiya", "error_validation"))
    assert error is not None and error.status == "error" and error.error_type == "validation"
    assert "phone is invalid" in error.error_text and "+998901234567" not in error.error_text
    inner = protocol.read_envelope({"status": "success", "data": {"response_code": "4009"}})
    assert inner is not None and inner.response_code == 4009
    bad = protocol.read_envelope({"status": "success", "response_code": "²"})
    assert bad is not None and not bad.code_readable


def test_the_contract_id_is_read_from_paymart_client_with_fallbacks() -> None:
    assert protocol.contract_id_of({"contract_id": 5, "id": 6}) == 5
    assert protocol.contract_id_of({"id": 6}) == 6
    assert protocol.contract_id_of({"contract_id": "7"}) == 7
    assert protocol.contract_id_of({"contract_id": 0, "id": 6}) == 6
    assert protocol.contract_id_of({"contract_id": True}) is None
    assert protocol.contract_id_of({"name": "x"}) is None
    assert protocol.contract_id_of("12") is None
    assert protocol.contract_id_of(None) is None


# --- buyers/check-status ----------------------------------------------------------------------------------


def test_check_buyer_sends_the_phone_as_an_integer_with_the_bearer_header() -> None:
    script = Script().on("POST", protocol.PATH_BUYER_CHECK, reply("uzum_nasiya", "buyer_verified"))
    buyer = nasiya(script).check_buyer(PHONE)
    (request,) = script.requests
    assert str(request.url) == f"{BASE}{protocol.PATH_BUYER_CHECK}"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert json.loads(request.content) == {"phone": 998901234567}
    assert buyer.category == BUYER_VERIFIED and buyer.can_buy
    assert buyer.buyer_id == BUYER_ID and buyer.status == 4 and buyer.has_limit
    assert buyer.balance == Decimal("12000000.00")
    assert buyer.available_periods == ("3", "6", "12")
    assert buyer.webview == "https://nasiya.uz/register/55102"


def test_an_unregistered_buyer_gets_the_registration_webview() -> None:
    script = Script().on("POST", protocol.PATH_BUYER_CHECK, reply("uzum_nasiya", "buyer_unregistered"))
    buyer = nasiya(script).check_buyer(PHONE)
    assert buyer.category == BUYER_NEEDS_REGISTRATION and not buyer.can_buy
    assert buyer.webview == "https://nasiya.uz/register/55102"


def test_a_blocked_buyer_is_refused_and_an_empty_webview_is_none() -> None:
    script = Script().on("POST", protocol.PATH_BUYER_CHECK, reply("uzum_nasiya", "buyer_blocked"))
    buyer = nasiya(script).check_buyer(PHONE)
    assert buyer.category == BUYER_REFUSED and not buyer.can_buy and buyer.webview is None


@pytest.mark.parametrize(
    "patch", [{"is_in_black_list": True}, {"has_overdue_contracts": True}], ids=["blacklist", "overdue"]
)
def test_a_verified_buyer_on_the_blacklist_or_with_overdue_contracts_cannot_buy(
    patch: dict[str, object],
) -> None:
    body = load("uzum_nasiya", "buyer_verified")
    body["data"].update(patch)
    script = Script().on("POST", protocol.PATH_BUYER_CHECK, httpx.Response(200, json=body))
    assert not nasiya(script).check_buyer(PHONE).can_buy


def test_a_non_https_webview_is_dropped() -> None:
    body = load("uzum_nasiya", "buyer_unregistered")
    body["data"]["webview"] = "http://nasiya.uz/register/1"
    script = Script().on("POST", protocol.PATH_BUYER_CHECK, httpx.Response(200, json=body))
    assert nasiya(script).check_buyer(PHONE).webview is None


@pytest.mark.parametrize(
    "patch",
    [{"status": "4"}, {"status": None}, {"status": 4, "buyer_id": None}, {"status": 4, "buyer_id": 0}],
)
def test_a_buyer_answer_we_cannot_read_is_unexpected(patch: dict[str, object]) -> None:
    body = load("uzum_nasiya", "buyer_verified")
    body["data"].update(patch)
    script = Script().on("POST", protocol.PATH_BUYER_CHECK, httpx.Response(200, json=body))
    with pytest.raises(NasiyaUnexpectedAnswer):
        nasiya(script).check_buyer(PHONE)


def test_a_phone_we_would_never_send_is_rejected_before_sending() -> None:
    script = Script()
    with pytest.raises(NasiyaRejected) as refused:
        nasiya(script).check_buyer("998901234567")
    assert refused.value.code == "invalid_phone"
    assert script.requests == []


# --- orders/calculate -------------------------------------------------------------------------------------


def test_calculate_sends_the_buyer_and_the_products_and_reads_every_tariff() -> None:
    script = Script().on("POST", protocol.PATH_CALCULATE, reply("uzum_nasiya", "calculate_ok"))
    tariffs = nasiya(script).calculate(BUYER_ID, [CalcLine(product_id=11, price=250_000, amount=4)])
    assert json.loads(script.requests[0].content) == {
        "user_id": BUYER_ID,
        "products": [{"product_id": 11, "price": 250_000, "amount": 4}],
    }
    three, twelve = tariffs
    assert (three.tariff, three.period_months, three.available, three.status) == ("3 Default", 3, True, 0)
    assert three.total == Decimal(1_090_000) and three.origin == Decimal(1_000_000)
    assert three.month == Decimal(363_334) and three.first_payment_date is not None
    assert three.first_payment_date.isoformat() == "2026-01-05"
    assert (three.title_uz, three.title_ru, three.is_promo, three.client_photo_upload) == (
        "3 oy",
        "3 мес.",
        False,
        False,
    )
    assert not twelve.available and twelve.status == 2 and twelve.error_message == "Limit is not enough"
    assert twelve.total == Decimal("1480000.5") and twelve.origin == Decimal(1_000_000)
    assert twelve.client_photo_upload is True


def test_an_unavailable_flag_or_status_makes_a_tariff_unavailable() -> None:
    body = load("uzum_nasiya", "calculate_ok")
    body["data"][0]["status"] = 1  # is_available true but status 1
    script = Script().on("POST", protocol.PATH_CALCULATE, httpx.Response(200, json=body))
    assert not nasiya(script).calculate(BUYER_ID, [CalcLine(11, 5, 1)])[0].available


def test_an_unreadable_tariff_is_skipped_but_an_answer_of_only_such_is_unexpected() -> None:
    body = load("uzum_nasiya", "calculate_ok")
    body["data"].append({"tariff": "broken"})
    script = Script().on("POST", protocol.PATH_CALCULATE, httpx.Response(200, json=body))
    assert [t.tariff for t in nasiya(script).calculate(BUYER_ID, [CalcLine(11, 5, 1)])] == [
        "3 Default",
        "12 Default",
    ]
    only_broken = {"status": "success", "data": [{"tariff": "broken"}]}
    script = Script().on("POST", protocol.PATH_CALCULATE, httpx.Response(200, json=only_broken))
    with pytest.raises(NasiyaUnexpectedAnswer):
        nasiya(script).calculate(BUYER_ID, [CalcLine(11, 5, 1)])


def test_no_tariff_at_all_is_an_empty_list_and_a_non_list_is_unexpected() -> None:
    script = Script().on(
        "POST", protocol.PATH_CALCULATE, httpx.Response(200, json={"status": "success", "data": []})
    )
    assert nasiya(script).calculate(BUYER_ID, [CalcLine(11, 5, 1)]) == []
    script = Script().on(
        "POST", protocol.PATH_CALCULATE, httpx.Response(200, json={"status": "success", "data": {}})
    )
    with pytest.raises(NasiyaUnexpectedAnswer):
        nasiya(script).calculate(BUYER_ID, [CalcLine(11, 5, 1)])


@pytest.mark.parametrize(
    ("buyer_id", "products"),
    [
        (0, [CalcLine(1, 5, 1)]),
        (BUYER_ID, []),
        (BUYER_ID, [CalcLine(1, 0, 1)]),
        (BUYER_ID, [CalcLine(1, 5, 0)]),
    ],
)
def test_a_calculation_nasiya_would_refuse_is_never_sent(buyer_id: int, products: list[CalcLine]) -> None:
    script = Script()
    with pytest.raises(NasiyaRejected) as refused:
        nasiya(script).calculate(buyer_id, products)
    assert refused.value.code == "invalid_request"
    assert script.requests == []


# --- POST /api/v1/orders ----------------------------------------------------------------------------------


def test_create_sends_the_documented_body_with_the_configured_category_and_unit() -> None:
    script = Script().on("POST", protocol.PATH_CREATE, reply("uzum_nasiya", "order_ok"))
    contract = create(nasiya(script))
    assert (contract.contract_id, contract.order_id) == (CONTRACT_ID, 77123)  # type: ignore[attr-defined]
    assert contract.webview_path == "https://nasiya.uz/sign/880021"  # type: ignore[attr-defined]
    assert contract.client_act_pdf == "https://nasiya.uz/act/880021.pdf"  # type: ignore[attr-defined]
    (request,) = script.requests
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert json.loads(request.content) == {
        "user_id": BUYER_ID,
        "period": "3 Default",
        "ext_order_id": "gd-41-ab12cd",
        "callback": RETURN_URL,
        "products": [
            {
                "amount": 2,
                "name": "Serum",
                "price": 250_000,
                "category": CATEGORY,
                "unit_id": UNIT,
                "product_id": 11,
            },
            {
                "amount": 1,
                "name": "Cream",
                "price": 90_000,
                "category": CATEGORY,
                "unit_id": UNIT,
                "imei": "123456789012345",
            },
        ],
    }


def test_the_callback_is_optional() -> None:
    script = Script().on("POST", protocol.PATH_CREATE, reply("uzum_nasiya", "order_ok"))
    create(nasiya(script), callback_url=None)
    assert "callback" not in json.loads(script.requests[0].content)


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"buyer_id": 0}, "invalid_request"),
        ({"tariff": " "}, "invalid_request"),
        ({"ext_order_id": ""}, "invalid_request"),
        ({"lines": []}, "invalid_request"),
        ({"lines": [ContractLine(name=" ", price=5, amount=1)]}, "invalid_request"),
        ({"lines": [ContractLine(name="x", price=0, amount=1)]}, "invalid_request"),
        ({"lines": [ContractLine(name="x", price=5, amount=0)]}, "invalid_request"),
        ({"callback_url": "http://glowderma.uz/x"}, "invalid_url"),
    ],
)
def test_a_contract_we_know_nasiya_would_refuse_is_never_sent(
    overrides: dict[str, object], code: str
) -> None:
    script = Script()
    with pytest.raises(NasiyaRejected) as refused:
        create(nasiya(script), **overrides)
    assert refused.value.code == code
    assert script.requests == []


def test_an_adapter_without_category_or_unit_sends_nothing() -> None:
    script = Script()
    adapter = LiveUzumNasiya(
        base_url=BASE, token=TOKEN, category_id=0, unit_id=UNIT, transport=script.transport
    )
    with pytest.raises(NasiyaNotProcessed):
        create(adapter)
    assert script.requests == []


def test_contract_id_falls_back_to_id_and_a_missing_one_is_unexpected() -> None:
    body = load("uzum_nasiya", "order_ok")
    body["data"]["paymart_client"] = {"id": 4242}
    script = Script().on("POST", protocol.PATH_CREATE, httpx.Response(200, json=body))
    contract = create(nasiya(script))
    assert contract.contract_id == 4242 and contract.order_id is None  # type: ignore[attr-defined]
    body["data"]["paymart_client"] = {"name": "x"}
    script = Script().on("POST", protocol.PATH_CREATE, httpx.Response(200, json=body))
    with pytest.raises(NasiyaUnexpectedAnswer) as failure:
        create(nasiya(script))
    assert failure.value.sent and failure.value.contract_id is None
    assert len(script.requests) == 1  # never resent


def test_an_answer_with_a_contract_but_no_signing_link_names_the_contract() -> None:
    body = load("uzum_nasiya", "order_ok")
    body["data"]["webview_path"] = "http://nasiya.uz/sign/1"
    script = Script().on("POST", protocol.PATH_CREATE, httpx.Response(200, json=body))
    with pytest.raises(NasiyaUnexpectedAnswer) as failure:
        create(nasiya(script))
    assert failure.value.contract_id == CONTRACT_ID  # the caller can cancel it


# --- contracts/check-status, confirm, cancel --------------------------------------------------------------


def test_contract_status_reads_the_contract_status_and_the_signature() -> None:
    script = Script().on(
        "POST", protocol.PATH_CONTRACT_STATUS, reply("uzum_nasiya", "contract_status_active")
    )
    status = nasiya(script).contract_status(CONTRACT_ID)
    assert (status.contract_id, status.contract_status, status.is_signed) == (CONTRACT_ID, 1, True)
    assert json.loads(script.requests[0].content) == {"contract_id": CONTRACT_ID}
    script = Script().on(
        "POST", protocol.PATH_CONTRACT_STATUS, reply("uzum_nasiya", "contract_status_unsigned")
    )
    status = nasiya(script).contract_status(CONTRACT_ID)
    assert (status.contract_status, status.is_signed) == (0, False)


def test_a_status_answer_for_another_contract_or_unreadable_is_unexpected() -> None:
    body = load("uzum_nasiya", "contract_status_active")
    body["data"]["contract_id"] = 1
    script = Script().on("POST", protocol.PATH_CONTRACT_STATUS, httpx.Response(200, json=body))
    with pytest.raises(NasiyaUnexpectedAnswer):
        nasiya(script).contract_status(CONTRACT_ID)
    for patch in ({"contract_status": "1"}, {"is_signed": "yes"}, {"contract_status": None}):
        body = load("uzum_nasiya", "contract_status_active")
        body["data"].update(patch)
        script = Script().on("POST", protocol.PATH_CONTRACT_STATUS, httpx.Response(200, json=body))
        with pytest.raises(NasiyaUnexpectedAnswer):
            nasiya(script).contract_status(CONTRACT_ID)


def test_an_unknown_contract_status_is_passed_on() -> None:
    body = load("uzum_nasiya", "contract_status_active")
    body["data"]["contract_status"] = 77
    script = Script().on("POST", protocol.PATH_CONTRACT_STATUS, httpx.Response(200, json=body))
    status = nasiya(script).contract_status(CONTRACT_ID)
    assert status.contract_status == 77 and status.contract_status not in protocol.CONTRACT_STATUSES


def test_confirm_returns_the_act() -> None:
    script = Script().on("POST", protocol.PATH_CONFIRM, reply("uzum_nasiya", "confirm_ok"))
    confirmation = nasiya(script).confirm_contract(CONTRACT_ID)
    assert confirmation.client_act_pdf == "https://nasiya.uz/act/880021.pdf"
    assert json.loads(script.requests[0].content) == {"contract_id": CONTRACT_ID}


def test_confirm_without_an_act_is_still_a_confirmation() -> None:
    script = Script().on(
        "POST",
        protocol.PATH_CONFIRM,
        httpx.Response(200, json={"status": "success", "data": [], "response_code": 0}),
    )
    assert nasiya(script).confirm_contract(CONTRACT_ID).client_act_pdf is None


def test_cancel_posts_the_contract_id_and_accepts_empty_data() -> None:
    script = Script().on("POST", protocol.PATH_CANCEL, reply("uzum_nasiya", "cancel_ok"))
    nasiya(script).cancel_contract(CONTRACT_ID)
    assert json.loads(script.requests[0].content) == {"contract_id": CONTRACT_ID}


@pytest.mark.parametrize("bad", [0, -3, True])
def test_calls_with_an_id_that_is_not_a_contract_id_never_leave(bad: int) -> None:
    script = Script()
    adapter = nasiya(script)
    for call in (adapter.contract_status, adapter.confirm_contract, adapter.cancel_contract):
        with pytest.raises(NasiyaRejected):
            call(bad)
    assert script.requests == []


# --- SMS --------------------------------------------------------------------------------------------------


def test_the_sms_endpoints_take_the_phone_as_text() -> None:
    script = (
        Script()
        .on("POST", protocol.PATH_SMS_SEND, reply("uzum_nasiya", "sms_sent"))
        .on("POST", protocol.PATH_SMS_CHECK, reply("uzum_nasiya", "sms_checked"))
    )
    adapter = nasiya(script)
    challenge = adapter.send_sms_code(PHONE, CONTRACT_ID)
    assert challenge.hashed == "e3b0c44298fc1c149afbf4c8996fb924" and challenge.is_registered
    assert json.loads(script.requests[0].content) == {"phone": "998901234567", "contract_id": CONTRACT_ID}
    checked = adapter.check_sms_code(PHONE, CONTRACT_ID, "123456")
    assert (checked.contract_id, checked.message) == (CONTRACT_ID, "OK")
    assert json.loads(script.requests[1].content) == {
        "phone": "998901234567",
        "contract_id": CONTRACT_ID,
        "code": "123456",
    }


@pytest.mark.parametrize("code", ["", "12", "123456789", "12 456", "١٢٣٤٥٦"])
def test_a_code_that_is_not_digits_never_leaves(code: str) -> None:
    script = Script()
    with pytest.raises(NasiyaRejected):
        nasiya(script).check_sms_code(PHONE, CONTRACT_ID, code)
    assert script.requests == []


# --- the HTTP-200 envelope and response codes -------------------------------------------------------------


def test_http_200_with_status_error_is_a_refusal_never_a_success() -> None:
    script = Script().on("POST", protocol.PATH_BUYER_CHECK, reply("uzum_nasiya", "error_validation"))
    with pytest.raises(NasiyaRejected) as refused:
        nasiya(script).check_buyer(PHONE)
    assert refused.value.code == "validation" and refused.value.response_code is None
    assert "+998901234567" not in refused.value.message  # a phone in the provider text is masked


def test_http_200_with_a_nonzero_response_code_is_a_refusal_even_with_status_success() -> None:
    body = {"status": "success", "error": [], "data": [], "response_code": 4004}
    script = Script().on("POST", protocol.PATH_CANCEL, httpx.Response(200, json=body))
    with pytest.raises(NasiyaRejected) as refused:
        nasiya(script).cancel_contract(CONTRACT_ID)
    assert refused.value.code == "4004" and refused.value.response_code == 4004


@pytest.mark.parametrize("code", [4004, 4005, 4009, 4010, 5003, 5005, 4242])
def test_definitive_response_codes_are_rejections_with_the_code(code: int) -> None:
    body = {"status": "error", "error": [{"type": "x", "text": "no"}], "data": [], "response_code": code}
    script = Script().on(
        "POST", protocol.PATH_CONFIRM, httpx.Response(400, json=body)
    )  # a business error is a 400
    with pytest.raises(NasiyaRejected) as refused:
        nasiya(script).confirm_contract(CONTRACT_ID)
    assert refused.value.code == str(code) and refused.value.response_code == code
    assert len(script.requests) == 1


def test_a_business_error_with_4009_keeps_its_message() -> None:
    script = Script().on("POST", protocol.PATH_CANCEL, reply("uzum_nasiya", "error_4009", status=400))
    with pytest.raises(NasiyaRejected) as refused:
        nasiya(script).cancel_contract(CONTRACT_ID)
    assert refused.value.code == "4009" and "incorrect status" in refused.value.message


def test_response_code_1000_is_unavailable_and_sent_never_resent() -> None:
    script = Script().on("POST", protocol.PATH_CREATE, reply("uzum_nasiya", "error_1000"))
    with pytest.raises(NasiyaUnavailable) as failure:
        create(nasiya(script))
    assert failure.value.sent and not isinstance(failure.value, NasiyaNotProcessed)
    assert len(script.requests) == 1


def test_response_code_6001_is_not_processed() -> None:
    body = {
        "status": "error",
        "error": [{"type": "limit", "text": "max request limit"}],
        "response_code": 6001,
    }
    script = Script().on("POST", protocol.PATH_CONTRACT_STATUS, httpx.Response(200, json=body))
    with pytest.raises(NasiyaNotProcessed) as failure:
        nasiya(script).contract_status(CONTRACT_ID)
    assert not failure.value.sent


def test_a_response_code_we_cannot_read_is_unexpected() -> None:
    body = {"status": "success", "data": [], "response_code": "soon"}
    script = Script().on("POST", protocol.PATH_CANCEL, httpx.Response(200, json=body))
    with pytest.raises(NasiyaUnexpectedAnswer):
        nasiya(script).cancel_contract(CONTRACT_ID)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={}),  # no status at all
        httpx.Response(200, json={"status": "maybe", "data": {}}),
    ],
)
def test_an_envelope_we_cannot_read_is_unexpected(response: httpx.Response) -> None:
    script = Script().on("POST", protocol.PATH_CONTRACT_STATUS, response)
    with pytest.raises(NasiyaUnexpectedAnswer):
        nasiya(script).contract_status(CONTRACT_ID)


@pytest.mark.parametrize(
    ("responder", "error"),
    [
        (connect_error, NasiyaNotProcessed),
        (httpx.Response(429), NasiyaNotProcessed),
        (httpx.Response(408), NasiyaNotProcessed),
        (httpx.Response(401), NasiyaNotProcessed),
        (httpx.Response(403), NasiyaNotProcessed),
        (httpx.Response(302, headers={"Location": "https://elsewhere/"}), NasiyaNotProcessed),
        (read_timeout, NasiyaUnavailable),
        (httpx.Response(500), NasiyaUnavailable),
        (httpx.Response(502, json={"status": "error"}), NasiyaUnavailable),
        (httpx.Response(400, content=b"<html>"), NasiyaRejected),
        (httpx.Response(404, json=[]), NasiyaRejected),
    ],
)
def test_http_failures_are_typed(responder: object, error: type[Exception]) -> None:
    script = Script().on("POST", protocol.PATH_CONTRACT_STATUS, responder)  # type: ignore[arg-type]
    with pytest.raises(error):
        nasiya(script).contract_status(CONTRACT_ID)


def test_a_read_timeout_is_never_resent_and_a_connect_error_proves_nothing_left() -> None:
    script = Script().on("POST", protocol.PATH_CREATE, read_timeout)
    with pytest.raises(NasiyaUnavailable) as failure:
        create(nasiya(script))
    assert failure.value.sent and len(script.requests) == 1
    script = Script().on("POST", protocol.PATH_CREATE, connect_error)
    with pytest.raises(NasiyaNotProcessed) as failure:
        create(nasiya(script))
    assert not failure.value.sent


@pytest.mark.parametrize("status", [401, 403])
def test_auth_failures_are_logged_without_the_token(status: int, caplog: pytest.LogCaptureFixture) -> None:
    script = Script().on("POST", protocol.PATH_BUYER_CHECK, httpx.Response(status))
    with caplog.at_level(logging.DEBUG), pytest.raises(NasiyaNotProcessed):
        nasiya(script).check_buyer(PHONE)
    assert "uzum_nasiya.auth_failed" in caplog.text
    assert TOKEN not in caplog.text


def test_the_token_never_reaches_a_log_line_on_success_or_a_refusal(caplog: pytest.LogCaptureFixture) -> None:
    script = (
        Script()
        .on("POST", protocol.PATH_CREATE, reply("uzum_nasiya", "order_ok"))
        .on("POST", protocol.PATH_CANCEL, reply("uzum_nasiya", "error_4009", status=400))
    )
    adapter = nasiya(script)
    with caplog.at_level(logging.DEBUG):
        create(adapter)
        with pytest.raises(NasiyaRejected):
            adapter.cancel_contract(CONTRACT_ID)
    assert caplog.text
    assert TOKEN not in caplog.text and "Bearer" not in caplog.text
    assert "sign/880021" not in caplog.text  # nor the signing link


def test_the_token_is_never_in_the_url_or_the_body() -> None:
    script = Script().on("POST", protocol.PATH_CREATE, reply("uzum_nasiya", "order_ok"))
    create(nasiya(script))
    (request,) = script.requests
    assert TOKEN not in str(request.url) and TOKEN.encode() not in request.content


# --- configuration ----------------------------------------------------------------------------------------


def test_is_configured_needs_an_https_base_the_token_the_category_and_the_unit() -> None:
    def adapter(**overrides: object) -> LiveUzumNasiya:
        params: dict[str, object] = {
            "base_url": BASE,
            "token": TOKEN,
            "category_id": CATEGORY,
            "unit_id": UNIT,
        }
        params.update(overrides)
        return LiveUzumNasiya(**params)  # type: ignore[arg-type]

    assert adapter().is_configured()
    assert not adapter(base_url="http://x").is_configured()
    assert not adapter(token="  ").is_configured()  # noqa: S106
    assert not adapter(category_id=0).is_configured()
    assert not adapter(unit_id=0).is_configured()
